// Single-hand CPU pipeline. Reuses OpenCV palm detection and ncnn landmarks.
#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>
#include <opencv2/dnn.hpp>
#include "net.h"
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>
#include <memory>
#include <csignal>
#include "camera_live.hpp"
#include "flight_command.hpp"
#include "live_console.hpp"
static volatile sig_atomic_t liveStop=0;
static void stopLive(int){liveStop=1;}
using Clock=std::chrono::steady_clock;
double elapsed(Clock::time_point t){return std::chrono::duration<double,std::milli>(Clock::now()-t).count();}
using Palm=std::array<cv::Point2d,7>;
struct Seed { cv::Point2d lo,hi; Palm points; };
struct Hand { std::array<cv::Point3d,21> points; double score=0; bool valid=false; };
std::array<ncnn::Mat,4> landmarkOutputs(ncnn::Net& net,const cv::Mat& rgb){
    ncnn::Mat input(3,224,224);float* data=input;
    const unsigned char* pixels=rgb.ptr<unsigned char>();
    for(int k=0;k<224*224*3;k++)data[k]=pixels[k]*(1.f/255);
    auto ex=net.create_extractor();if(ex.input("in0",input))throw std::runtime_error("pose input");
    std::array<ncnn::Mat,4> out;const char* names[]={"out0","out1","out2","out3"};
    for(int k=0;k<4;k++)if(ex.extract(names[k],out[k]))throw std::runtime_error("pose output");
    return out;
}
cv::Point2d transform(const cv::Mat& m,cv::Point2d p){return {m.at<double>(0,0)*p.x+m.at<double>(0,1)*p.y+m.at<double>(0,2),m.at<double>(1,0)*p.x+m.at<double>(1,1)*p.y+m.at<double>(1,2)};}
void bounds(const Palm& p,cv::Point2d& lo,cv::Point2d& hi){lo=hi=p[0];for(auto x:p){lo.x=std::min(lo.x,x.x);lo.y=std::min(lo.y,x.y);hi.x=std::max(hi.x,x.x);hi.y=std::max(hi.y,x.y);}}
cv::Mat cropPad(const cv::Mat& image,cv::Point2d& lo,cv::Point2d& hi,double factor,double shift,cv::Point2d& bias,bool rotating){
    auto size=hi-lo;auto center=(hi+lo)*.5+cv::Point2d(0,shift*size.y);
    lo=center-size*(factor*.5);hi=center+size*(factor*.5);
    lo={double(std::max(0,std::min(image.cols,int(lo.x)))),double(std::max(0,std::min(image.rows,int(lo.y))))};
    hi={double(std::max(0,std::min(image.cols,int(hi.x)))),double(std::max(0,std::min(image.rows,int(hi.y))))};
    int w=int(hi.x-lo.x),h=int(hi.y-lo.y);
    if(w<2 || h<2) throw std::runtime_error("empty ROI");
    int side=rotating?int(std::hypot(w,h)):std::max(w,h);
    int left=(side-w)/2,top=(side-h)/2;
    // NumPy crops have no parent ROI; isolate the C++ view to keep identical black padding.
    cv::Mat out;cv::copyMakeBorder(image(cv::Rect(int(lo.x),int(lo.y),w,h)),out,top,side-h-top,left,side-w-left,cv::BORDER_CONSTANT|cv::BORDER_ISOLATED);
    bias=lo-cv::Point2d(left,top);return out;
}
bool detect(cv::dnn::Net& net,const cv::Mat& frame,Seed& seed){
    double ratio=192./std::max(frame.cols,frame.rows);
    int w=int(frame.cols*ratio),h=int(frame.rows*ratio),left=(192-w)/2,top=(192-h)/2;
    cv::Mat scaled,rgb;cv::resize(frame,scaled,{w,h});
    cv::copyMakeBorder(scaled,scaled,top,192-h-top,left,192-w-left,cv::BORDER_CONSTANT);
    cv::cvtColor(scaled,rgb,cv::COLOR_BGR2RGB);rgb.convertTo(rgb,CV_32F,1./255);
    int shape[]={1,192,192,3};cv::Mat blob(4,shape,CV_32F,rgb.data);
    std::vector<cv::Mat> out;net.setInput(blob);net.forward(out,net.getUnconnectedOutLayersNames());
    if(out.size()!=2 || out[0].total()!=2016*18 || out[1].total()!=2016) throw std::runtime_error("palm output shape");
    const float* scores=out[1].ptr<float>();int best=0;
    for(int i=1;i<2016;i++)if(scores[i]>scores[best])best=i;
    if(!std::isfinite(scores[best]) || scores[best]<0) return false; // sigmoid >= .5
    int grid=best<1152?24:12,repeats=best<1152?2:6,index=(best<1152?best:best-1152)/repeats;
    cv::Point2d anchor((index%grid+.5)/grid,(index/grid+.5)/grid);
    double scale=std::max(frame.cols,frame.rows);
    cv::Point2d bias(int(left/ratio),int(top/ratio));
    const float* d=out[0].ptr<float>()+best*18;
    auto center=(anchor+cv::Point2d(d[0]/192.,d[1]/192.))*scale-bias;
    auto half=cv::Point2d(d[2],d[3])*(scale/384.);
    seed.lo=center-half;seed.hi=center+half;
    for(int j=0;j<7;j++)seed.points[j]=(anchor+cv::Point2d(d[4+j*2]/192.,d[5+j*2]/192.))*scale-bias;
    return true;
}
Hand pose(ncnn::Net& net,const cv::Mat& frame,Seed seed){
    Hand hand;
    try {
        cv::Point2d bias;cv::Mat image=cropPad(frame,seed.lo,seed.hi,4,0,bias,true),rgb;
        cv::cvtColor(image,rgb,cv::COLOR_BGR2RGB);
        for(auto& p:seed.points)p-=bias;
        seed.lo-=bias;seed.hi-=bias;
        auto delta=seed.points[2]-seed.points[0];
        double angle=CV_PI/2-std::atan2(-delta.y,delta.x);
        angle-=2*CV_PI*std::floor((angle+CV_PI)/(2*CV_PI));angle*=180/CV_PI;
        auto rot=cv::getRotationMatrix2D((seed.lo+seed.hi)*.5,angle,1);
        cv::Mat rotated;cv::warpAffine(rgb,rotated,rot,rgb.size());
        for(auto& p:seed.points)p=transform(rot,p);
        cv::Point2d lo,hi,unused;bounds(seed.points,lo,hi);
        auto crop=cropPad(rotated,lo,hi,3,-.4,unused,false);
        cv::Mat resized;cv::resize(crop,resized,{224,224},0,0,cv::INTER_AREA);
        auto output=landmarkOutputs(net,resized);
        hand.score=((float*)output[1].data)[0];
        if(!std::isfinite(hand.score) || hand.score<.8) return hand;
        auto flat=output[0].reshape(63);if(flat.empty())throw std::runtime_error("pose shape");
        const float* values=flat;
        double scale=std::max(hi.x-lo.x,hi.y-lo.y)/224.;
        cv::Mat inverse;cv::invertAffineTransform(rot,inverse);
        auto center=transform(inverse,(lo+hi)*.5)+bias;
        double c=std::cos(angle*CV_PI/180),s=std::sin(angle*CV_PI/180);
        for(int k=0;k<21;k++){
            double x=(values[k*3]-112)*scale,y=(values[k*3+1]-112)*scale;
            hand.points[k]={x*c-y*s+center.x,x*s+y*c+center.y,values[k*3+2]*scale};
            if(!std::isfinite(hand.points[k].x) || !std::isfinite(hand.points[k].y) || !std::isfinite(hand.points[k].z))return hand;
        }
        hand.valid=true;
    } catch(const cv::Exception&) {return hand;}
      catch(const std::runtime_error& e){if(std::string(e.what())=="empty ROI")return hand;throw;}
    return hand;
}
bool nextSeed(const Hand& hand,const cv::Mat& frame,Seed& seed){
    const int ids[]={0,5,9,13,17,1,2};
    for(int k=0;k<7;k++)seed.points[k]={hand.points[ids[k]].x,hand.points[ids[k]].y};
    bounds(seed.points,seed.lo,seed.hi);auto size=seed.hi-seed.lo;
    auto center=(seed.lo+seed.hi)*.5;
    return size.x>6 && size.y>6 && std::max(size.x,size.y)<std::max(frame.cols,frame.rows) && center.x>=0 && center.y>=0 && center.x<frame.cols && center.y<frame.rows;
}
double joint(const cv::Point3d& a,const cv::Point3d& b,const cv::Point3d& c){
    auto u=a-b,v=c-b;double norm=cv::norm(u)*cv::norm(v);
    return norm<1e-10?1:u.dot(v)/norm;
}
std::string gesture(const Hand& h){
    if(!h.valid)return "NONE";
    bool extended[4],folded[4];
    for(int k=0;k<4;k++){
        int m=5+k*4;auto& p=h.points;
        double ratio=cv::norm(p[m+3]-p[0])/std::max(1e-9,cv::norm(p[m+1]-p[0]));
        extended[k]=joint(p[m],p[m+1],p[m+2])<std::cos(150*CV_PI/180) && joint(p[m+1],p[m+2],p[m+3])<std::cos(145*CV_PI/180) && ratio>1.1;
        folded[k]=ratio<1.05 && joint(p[m],p[m+1],p[m+2])>std::cos(150*CV_PI/180);
    }
    if(extended[0]&&extended[1]&&extended[2]&&extended[3])return "OPEN";
    if(extended[0]&&extended[1]&&folded[2]&&folded[3])return "V";
    if(folded[0]&&folded[1]&&folded[2]&&folded[3])return "FIST";
    return "OTHER";
}
Hand fullFramePose(ncnn::Net& net,const cv::Mat& frame){
    const double side=std::max(frame.cols,frame.rows),scale=side/224.;
    cv::Point2d center(frame.cols*.5,frame.rows*.5);
    auto matrix=cv::getRotationMatrix2D(center,0,1./scale);
    matrix.at<double>(0,2)+=112-center.x;matrix.at<double>(1,2)+=112-center.y;
    cv::Mat rgb,resized;cv::cvtColor(frame,rgb,cv::COLOR_BGR2RGB);
    cv::warpAffine(rgb,resized,matrix,{224,224},cv::INTER_LINEAR,cv::BORDER_CONSTANT);
    auto out=landmarkOutputs(net,resized);Hand hand;hand.score=((float*)out[1].data)[0];
    if(!std::isfinite(hand.score) || hand.score<.8)return hand;
    auto flat=out[0].reshape(63);if(flat.empty())throw std::runtime_error("pose shape");
    const float* values=flat;
    for(int k=0;k<21;k++){
        hand.points[k]={(values[k*3]-112)*scale+center.x,(values[k*3+1]-112)*scale+center.y,values[k*3+2]*scale};
        auto p=hand.points[k];if(!std::isfinite(p.x)||!std::isfinite(p.y)||!std::isfinite(p.z))return hand;
    }
    hand.valid=true;return hand;
}
int main(int argc,char** argv){
    try {
        if(argc<4 || argc>7)throw std::runtime_error("usage: tracking_bench model_dir sequence.bgr|live detector_interval [v_recovery=1] [live_frames=0] [command_uart=-|/dev/ttyPS1]");
        const bool recoverV=argc==4 || std::string(argv[4])=="1";
        if(argc>=5 && std::string(argv[4])!="0" && std::string(argv[4])!="1")throw std::runtime_error("v_recovery must be 0 or 1");
        const bool live=std::string(argv[2])=="live";
        const bool commands=argc==7;
        if(commands&&!live)throw std::runtime_error("flight commands require live camera");
        std::unique_ptr<LiveConsole> console;if(live)console.reset(new LiveConsole);
        FlightCommandPolicy commandPolicy;
        std::unique_ptr<FlightCommandSender> sender;
        if(commands){
            if(std::string(argv[6])!="-")sender.reset(new FlightCommandSender(argv[6]));
            printf("COMMAND_MODE %s freshness_ms=%d period_ms=%d V_frames=%u OPEN_frames=%u FIST_frames=%u\n",sender?"UART":"DRY_RUN",FlightCommandSender::freshnessMs,FlightCommandSender::periodMs,commandPolicy.unlockFrames,commandPolicy.openFrames,commandPolicy.fistFrames);fflush(stdout);
        }
        std::string dir=argv[1];int interval=std::stoi(argv[3]);if(interval<1 || interval>100)throw std::runtime_error("interval 1..100");
        cv::setNumThreads(2);auto palm=cv::dnn::readNet(dir+"/palm_detection_mediapipe_2023feb.onnx");
        ncnn::Net net;net.opt.num_threads=2;net.opt.use_fp16_packed=false;net.opt.use_fp16_storage=false;net.opt.use_fp16_arithmetic=false;net.opt.use_bf16_storage=false;
        if(net.load_param((dir+"/handpose_estimation_mediapipe_2023feb.ncnn.param").c_str()) || net.load_model((dir+"/handpose_estimation_mediapipe_2023feb.ncnn.bin").c_str()))throw std::runtime_error("ncnn load");
        std::ifstream in;std::unique_ptr<LiveCamera> camera;int w=640,h=360,count=0;
        if(live){camera.reset(new LiveCamera);count=argc>=6?std::stoi(argv[5]):0;if(count==0)count=0x7fffffff;if(count<1)throw std::runtime_error("invalid live frame count");signal(SIGINT,stopLive);signal(SIGTERM,stopLive);}
        else{if(argc==6)throw std::runtime_error("live_frames requires live source");in.open(argv[2],std::ios::binary);int32_t header[3]={};in.read((char*)header,sizeof(header));w=header[0];h=header[1];count=header[2];if(!in||w!=640||h!=360||count<1||count>600)throw std::runtime_error("invalid sequence");}
        // Warm both networks outside measurement; no state is retained from warmup.
        cv::Mat frame(h,w,CV_8UC3);if(live)camera->snapshot(frame);else{in.read((char*)frame.data,w*h*3);if(!in)throw std::runtime_error("short frame");}
        if(live){auto mean=cv::mean(frame);printf("LIVE_SOURCE_READY source=1280x720 input=640x360 mean_bgr=%.1f,%.1f,%.1f\n",mean[0],mean[1],mean[2]);fflush(stdout);}
        Seed seed;
        if(detect(palm,frame,seed))pose(net,frame,seed);
        if(!live)in.seekg(12);bool tracked=false;int age=0;double total=0;int detects=0,hands=0;
        int processed=0;
        auto lastCommandFrame=Clock::now();
        for(int i=0;i<count && !liveStop;i++){
            if(live&&console->stopRequested())break;
            auto captured=Clock::now();unsigned long seq=0;double captureMs=0;
            if(live){seq=camera->snapshot(frame);captureMs=elapsed(captured);}
            else{in.read((char*)frame.data,w*h*3);if(!in)throw std::runtime_error("short sequence");}
            auto start=Clock::now();bool redetect=!tracked || age>=interval;
            double detMs=0,poseMs=0,vMs=0,vScore=0;bool usedV=false;Hand hand;std::string reason=redetect?(tracked?"periodic":"acquire"):"track";
            if(redetect){auto t=Clock::now();tracked=detect(palm,frame,seed);detMs+=elapsed(t);detects++;age=0;}
            if(tracked){auto t=Clock::now();hand=pose(net,frame,seed);poseMs+=elapsed(t);}
            if(!hand.valid && !redetect){reason="recover";auto t=Clock::now();tracked=detect(palm,frame,seed);detMs+=elapsed(t);detects++;age=0;if(tracked){t=Clock::now();hand=pose(net,frame,seed);poseMs+=elapsed(t);}}
            // Large/partly clipped hands can defeat palm localization. Only a confident V may recover.
            if(!hand.valid && recoverV){auto t=Clock::now();auto candidate=fullFramePose(net,frame);vMs=elapsed(t);poseMs+=vMs;vScore=candidate.score;if(candidate.valid && gesture(candidate)=="V"){hand=candidate;usedV=true;reason="v_full_frame";age=0;}}
            tracked=hand.valid && nextSeed(hand,frame,seed);if(!tracked)hand.valid=false;
            if(hand.valid){age++;hands++;}else age=0;
            auto label=gesture(hand);double ms=elapsed(start);total+=ms;
            processed++;
            if(live){
                printf("[LIVE] frame=%lu gesture=%s confidence=%.3f processing=%.0fms capture=%.0fms fps=%.2f recovery=%d\n",seq,label.c_str(),hand.score,ms,captureMs,1000/(ms+captureMs),int(usedV));
                if(commands){
                    if(elapsed(lastCommandFrame)>FlightCommandSender::freshnessMs || elapsed(captured)>FlightCommandSender::freshnessMs)commandPolicy.previous=commandPolicy.consecutive=0;
                    double x=.5,y=.5;
                    if(hand.valid){x=y=0;for(int k:{0,5,9,13,17}){x+=hand.points[k].x/(5*w);y+=hand.points[k].y/(5*h);}}
                    auto c=commandPolicy.update(elapsed(captured)>FlightCommandSender::freshnessMs?"NONE":label,x,y);
                    if(sender)sender->update(c,captured);
                    lastCommandFrame=Clock::now();
                    printf("[COMMAND] frame=%lu action=%s raw=%u stable=%u x=%d y=%d output=%s age=%.0fms\n",seq,c.action.c_str(),c.raw,c.stable,c.x,c.y,sender?"UART":"DRY_RUN",elapsed(captured));
                }
                fflush(stdout);continue;
            }
            printf("TRACK_FRAME {\"frame\":%d,\"interval\":%d,\"reason\":\"%s\",\"detector\":%s,\"det_ms\":%.3f,\"pose_ms\":%.3f,\"ms\":%.3f,\"label\":\"%s\",\"presence\":%.8g,\"points\":[",i,interval,reason.c_str(),detMs>0?"true":"false",detMs,poseMs,ms,label.c_str(),hand.score);
            if(hand.valid)for(int k=0;k<21;k++)printf("%s%.6f,%.6f,%.6f",k?",":"",hand.points[k].x,hand.points[k].y,hand.points[k].z);
            printf("],\"v_recovery\":%s,\"v_ms\":%.3f,\"v_presence\":%.8g}\n",usedV?"true":"false",vMs,vScore);fflush(stdout);
        }
        if(!live && in.peek()!=EOF)throw std::runtime_error("trailing sequence data");
        if(live)printf("LIVE_STOPPED frames=%d\n",processed);
        else printf("TRACK_SUMMARY {\"interval\":%d,\"frames\":%d,\"detections\":%d,\"hands\":%d,\"total_ms\":%.3f,\"fps\":%.5f}\n",interval,count,detects,hands,total,count*1000/total);
    }catch(const std::exception& e){fprintf(stderr,"TRACK_ERROR %s\n",e.what());return 1;}
    return 0;
}
