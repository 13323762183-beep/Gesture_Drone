#include "net.h"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 5) { fprintf(stderr,"param bin input.f32|zero threads\n"); return 2; }
    const int threads=atoi(argv[4]);
    if(threads<1 || threads>2) return 2;
    ncnn::Net net;
    net.opt.num_threads=threads;
    net.opt.use_vulkan_compute=false;
    net.opt.use_fp16_packed=false;
    net.opt.use_fp16_storage=false;
    net.opt.use_fp16_arithmetic=false;
    net.opt.use_bf16_storage=false;
    if(net.load_param(argv[1]) || net.load_model(argv[2])) return 3;
    // pnnx preserves NHWC; its leading Permute converts to convolution CHW.
    ncnn::Mat input(3,224,224);
    input.fill(0.f);
    if(std::string(argv[3])!="zero") {
        FILE* f=fopen(argv[3],"rb");
        if(!f) return 4;
        size_t n=fread(input.data,sizeof(float),224*224*3,f);
        const int extra=fgetc(f); fclose(f);
        if(n!=224*224*3 || extra!=EOF) return 4;
    }
    std::vector<double> times;
    ncnn::Mat outputs[4];
    const char* names[]={"out0","out1","out2","out3"};
    const int counts[]={63,1,1,63};
    for(int i=0;i<8;i++) {
        auto t=std::chrono::steady_clock::now();
        auto ex=net.create_extractor();
        if(ex.input("in0",input)) return 5;
        for(int j=0;j<4;j++) if(ex.extract(names[j],outputs[j])) return 6;
        double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-t).count();
        if(i>=3) times.push_back(ms);
    }
    std::sort(times.begin(),times.end());
    printf("NCNN_RESULT {\"input\":\"%s\",\"threads\":%d,\"median_ms\":%.6f,\"outputs\":[",argv[3],threads,times[2]);
    for(int j=0;j<4;j++) {
        if(outputs[j].w*outputs[j].h*outputs[j].d*outputs[j].c!=counts[j] || outputs[j].elempack!=1) {
            fprintf(stderr,"unexpected output %d: dims=%d w=%d h=%d d=%d c=%d pack=%d\n",j,outputs[j].dims,outputs[j].w,outputs[j].h,outputs[j].d,outputs[j].c,outputs[j].elempack);
            return 7;
        }
        if(j) printf(","); printf("[");
        ncnn::Mat flat=outputs[j].reshape(counts[j]);
        if(flat.empty()) return 7;
        for(int k=0;k<counts[j];k++) {
            float v=((float*)flat.data)[k];
            if(!std::isfinite(v)) return 8;
            printf("%s%.9g",k?",":"",v);
        }
        printf("]");
    }
    printf("]}\n");
    return 0;
}
