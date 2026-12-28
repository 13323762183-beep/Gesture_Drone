#pragma once
#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>
#include <sys/mman.h>
#include <fcntl.h>
#include <unistd.h>
#include <fstream>
#include <cstdio>
#include <cstring>
#include <stdexcept>

class LiveCamera {
    int fd=-1;volatile uint32_t* regs=nullptr;const unsigned char* pixels=nullptr;
    unsigned long sequence=0;
    void waitFrame(){
        regs[0x34/4]=0x7ff0;
        auto end=std::chrono::steady_clock::now()+std::chrono::seconds(2);
        while(!(regs[0x34/4]&0x1000)){
            if(std::chrono::steady_clock::now()>end){char message[100];snprintf(message,sizeof(message),"camera frame timeout status=%08x",regs[0x34/4]);throw std::runtime_error(message);}
            usleep(500);
        }
        if(regs[0x34/4]&0xff0){char message[100];snprintf(message,sizeof(message),"camera DMA status=%08x",regs[0x34/4]);throw std::runtime_error(message);}
        sequence++;
    }
public:
    LiveCamera(){
        std::ifstream map("/proc/iomem");std::string line;bool reserved=false;
        while(std::getline(map,line))if(line.find(": System RAM")!=std::string::npos){unsigned long long start,end;if(sscanf(line.c_str(),"%llx-%llx",&start,&end)==2){if(end>=0x30000000ULL)throw std::runtime_error("camera DDR overlaps Linux RAM");reserved=true;}}
        if(!reserved)throw std::runtime_error("cannot verify reserved camera DDR");
        fd=open("/dev/mem",O_RDWR|O_SYNC);if(fd<0)throw std::runtime_error("open /dev/mem");
        void* info=mmap(nullptr,4096,PROT_READ,MAP_SHARED,fd,0x30f00000);
        if(info==MAP_FAILED)throw std::runtime_error("camera metadata mmap");
        auto words=(volatile uint32_t*)info;bool valid=words[0]==0x43414d31 && words[1]==1280 && words[2]==720 && words[3]==3840;
        munmap(info,4096);if(!valid)throw std::runtime_error("camera bootstrap not ready");
        void* r=mmap(nullptr,4096,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0x43010000);
        if(r==MAP_FAILED)throw std::runtime_error("camera register mmap");regs=(volatile uint32_t*)r;
        void* p=mmap(nullptr,1280*720*3,PROT_READ,MAP_SHARED,fd,0x30000000);
        if(p==MAP_FAILED)throw std::runtime_error("camera frame mmap");pixels=(const unsigned char*)p;
        regs[0x30/4]=(regs[0x30/4]&~0x00ff0010U)|0x00011003;
        waitFrame();
    }
    ~LiveCamera(){if(regs){regs[0xac/4]=0x30000000;regs[0xa0/4]=720;munmap((void*)regs,4096);}if(pixels)munmap((void*)pixels,1280*720*3);if(fd>=0)close(fd);}
    unsigned long snapshot(cv::Mat& image){
        cv::Mat full(720,1280,CV_8UC3);
        // The existing bit has one frame store. Re-point it at a second reserved buffer
        // and wait for two frame boundaries before copying the now inactive HDMI buffer.
        regs[0xac/4]=0x30400000;regs[0xa0/4]=720;
        try{waitFrame();waitFrame();memcpy(full.data,pixels,1280*720*3);}
        catch(...){regs[0xac/4]=0x30000000;regs[0xa0/4]=720;throw;}
        regs[0xac/4]=0x30000000;regs[0xa0/4]=720;
        cv::resize(full,image,{640,360},0,0,cv::INTER_AREA);return sequence;
    }
};
