#pragma once
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <string>

// Existing WeAct CMD1 meanings and 96x72 position grid, independent of recognition.
struct FlightCommand {
    std::string action="STOP";
    unsigned raw=0,stable=0;
    int x=48,y=36;
};
struct FlightCommandPolicy {
    unsigned previous=0,consecutive=0;
    unsigned unlockFrames=2,openFrames=1,fistFrames=1;
    int xmin=34,xmax=61,ymin=25,ymax=46;
    bool reverseForwardBack=false;
    FlightCommand update(const std::string& label,double x,double y) {
        FlightCommand c;
        c.raw=label=="V"?1:label=="OPEN"?2:label=="FIST"?3:0;
        bool coordinates=std::isfinite(x)&&std::isfinite(y)&&x>=0&&x<1&&y>=0&&y<1;
        if(!coordinates)c.raw=0;
        c.x=coordinates?int(x*96):48;
        c.y=coordinates?int(y*72):36;
        consecutive=c.raw==previous?std::min(consecutive+1,1000U):1;
        previous=c.raw;
        unsigned required=c.raw==1?unlockFrames:c.raw==2?openFrames:fistFrames;
        if(!c.raw||consecutive<std::max(1U,required))return c;
        c.stable=c.raw;
        if(c.raw==1)c.action="UNLOCK";
        else if(c.raw==3)c.action="LAND";
        else if(c.x>=xmin&&c.x<=xmax&&c.y>=ymin&&c.y<=ymax)c.action="HOLD";
        else {
            int dx=c.x-48,dy=c.y-36;
            if(std::abs(dx)*72>=std::abs(dy)*96)c.action=dx<0?"LEFT":"RIGHT";
            else c.action=(dy<0)!=reverseForwardBack?"FORWARD":"BACK";
        }
        return c;
    }
};
inline uint16_t flightCrc(const std::string& s) {
    uint16_t crc=0xffff;
    for(unsigned char c:s){crc^=uint16_t(c)<<8;for(int i=0;i<8;i++)crc=crc&0x8000?uint16_t((crc<<1)^0x1021):uint16_t(crc<<1);}
    return crc;
}
inline std::string flightPacket(const FlightCommand& c,uint32_t seq) {
    char payload[100],suffix[10];
    snprintf(payload,sizeof(payload),"CMD1,%u,%s,%u,%u,%d,%d",seq,c.action.c_str(),c.raw,c.stable,c.x,c.y);
    snprintf(suffix,sizeof(suffix),"*%04X\n",flightCrc(payload));
    return std::string(payload)+suffix;
}
inline bool flightResultFresh(long long ageMs){return ageMs>=0&&ageMs<=1500;}

#ifdef __linux__
#include <atomic>
#include <chrono>
#include <mutex>
#include <thread>
#include <stdexcept>
#include <cerrno>
#include <fcntl.h>
#include <termios.h>
#include <unistd.h>
class FlightCommandSender {
    int fd=-1;
    std::atomic<bool> running{true},failed{false};
    std::thread worker;
    std::mutex lock;
    FlightCommand current;
    std::chrono::steady_clock::time_point published;
    bool ready=false;
    uint32_t sequence=0;
    void send(const std::string& data) {
        // Nonblocking: congestion is a failed link, never an indefinitely blocked sender.
        ssize_t n=::write(fd,data.data(),data.size());
        if(n!=ssize_t(data.size()))failed=true;
    }
public:
    enum {freshnessMs=1500,periodMs=50};
    explicit FlightCommandSender(const std::string& path) {
        if(path!="/dev/ttyPS1")throw std::runtime_error("flight UART must be /dev/ttyPS1; ttyPS0 is the console");
        fd=::open(path.c_str(),O_WRONLY|O_NOCTTY|O_NONBLOCK);
        if(fd<0)throw std::runtime_error("cannot open flight UART; enable PS UART0 in camera device tree");
        termios t={};
        if(tcgetattr(fd,&t)){::close(fd);fd=-1;throw std::runtime_error("flight UART termios read failed");}
        cfmakeraw(&t);cfsetispeed(&t,B115200);cfsetospeed(&t,B115200);
        t.c_cflag=(t.c_cflag&~(CSIZE|PARENB|CSTOPB|CRTSCTS))|CS8|CLOCAL|CREAD;
        if(tcsetattr(fd,TCSANOW,&t)){::close(fd);fd=-1;throw std::runtime_error("flight UART setup failed");}
        send("GC_HELLO\n");
        worker=std::thread([this]{
            while(running&&!failed){
                {
                    std::lock_guard<std::mutex> guard(lock);
                    auto age=std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now()-published).count();
                    // Inference already consumed part of source age. Only NEW results renew this lease.
                    if(ready&&flightResultFresh(age))send(flightPacket(current,++sequence));
                }
                std::this_thread::sleep_for(std::chrono::milliseconds(periodMs));
            }
        });
    }
    void update(const FlightCommand& c,std::chrono::steady_clock::time_point sourceTime) {
        if(failed)throw std::runtime_error("flight UART write failed");
        auto now=std::chrono::steady_clock::now();
        auto sourceAge=std::chrono::duration_cast<std::chrono::milliseconds>(now-sourceTime).count();
        std::lock_guard<std::mutex> guard(lock);current=c;published=now;ready=flightResultFresh(sourceAge);
    }
    ~FlightCommandSender(){running=false;if(worker.joinable())worker.join();if(fd>=0)::close(fd);}
};
#endif
