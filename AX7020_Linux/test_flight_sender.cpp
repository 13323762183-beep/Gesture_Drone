#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <string>
#include <atomic>
#include <chrono>
#include <mutex>
#include <thread>
#include <stdexcept>
#include <cerrno>
#include <fcntl.h>
#include <termios.h>
#include <unistd.h>
#include <vector>
#include <cassert>
using TestClock=std::chrono::steady_clock;
std::mutex outputMutex;
std::vector<TestClock::time_point> packets;
int fakeOpen(const char*,int){return 999;}
int fakeClose(int){return 0;}
int fakeGetAttr(int,termios* t){*t={};return 0;}
int fakeSetAttr(int,int,const termios*){return 0;}
ssize_t fakeWrite(int,const void* data,size_t size){
    if(size>=5&&std::string(static_cast<const char*>(data),5)=="CMD1,"){
        std::lock_guard<std::mutex> guard(outputMutex);packets.push_back(TestClock::now());
    }
    return size;
}
// Mock only the UART syscalls. Exercise the actual sender thread and its clock.
#define open fakeOpen
#define close fakeClose
#define write fakeWrite
#define tcgetattr fakeGetAttr
#define tcsetattr fakeSetAttr
#include "flight_command.hpp"
#undef open
#undef close
#undef write
#undef tcgetattr
#undef tcsetattr
int main(){
    FlightCommandSender sender("/dev/ttyPS1");
    for(int i=0;i<4;i++){
        sender.update(FlightCommand{},TestClock::now()-std::chrono::milliseconds(1000));
        std::this_thread::sleep_for(std::chrono::milliseconds(1000));
    }
    long long maxGap=0;
    {
        std::lock_guard<std::mutex> guard(outputMutex);
        assert(packets.size()>60);
        for(size_t i=1;i<packets.size();i++)maxGap=std::max(maxGap,std::chrono::duration_cast<std::chrono::milliseconds>(packets[i]-packets[i-1]).count());
        assert(maxGap<350);
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(1700));
    size_t stoppedCount;
    {std::lock_guard<std::mutex> guard(outputMutex);stoppedCount=packets.size();}
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    {std::lock_guard<std::mutex> guard(outputMutex);assert(packets.size()==stoppedCount);}
    // An already-stale input cannot restart the sender.
    sender.update(FlightCommand{},TestClock::now()-std::chrono::milliseconds(2000));
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    {std::lock_guard<std::mutex> guard(outputMutex);assert(packets.size()==stoppedCount);}
    printf("SENDER_TEST_PASS packets=%zu max_gap_ms=%lld expiry_pass=1 stale_input_rejected=1 mocked_uart=1\n",stoppedCount,maxGap);
}
