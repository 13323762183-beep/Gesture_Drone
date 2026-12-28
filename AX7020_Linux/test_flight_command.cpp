#include "flight_command.hpp"
#include "command_protocol.h"
#include <cassert>
#include <iostream>
static void check(const FlightCommand& c,const char* action) {
    assert(c.action==action);
    auto wire=flightPacket(c,7);assert(wire.back()=='\n');wire.pop_back();
    CommandPacket parsed={};assert(commandParse(wire.c_str(),parsed));
    assert(parsed.seq==7&&parsed.raw==c.raw&&parsed.stable==c.stable);
    wire[5]='8';assert(!commandParse(wire.c_str(),parsed));
}
int main(){
    FlightCommandPolicy p;
    check(p.update("V",.5,.5),"STOP");check(p.update("V",.5,.5),"UNLOCK");
    check(p.update("OPEN",.5,.5),"HOLD");
    check(p.update("OPEN",.1,.5),"LEFT");check(p.update("OPEN",.9,.5),"RIGHT");
    check(p.update("OPEN",.5,.1),"FORWARD");check(p.update("OPEN",.5,.9),"BACK");
    p.reverseForwardBack=true;check(p.update("OPEN",.5,.1),"BACK");
    check(p.update("FIST",.5,.5),"LAND");
    check(p.update("NONE",.5,.5),"STOP");check(p.update("OTHER",.5,.5),"STOP");
    check(p.update("V",.5,.5),"STOP"); // Fresh confirmation after disappearance.
    check(p.update("OPEN",-1,.5),"STOP");check(p.update("OPEN",NAN,.5),"STOP");
    check(p.update("OPEN",1,.5),"STOP");
    check(p.update("OPEN",1e300,.5),"STOP");
    assert(!flightResultFresh(-1)&&flightResultFresh(0)&&flightResultFresh(1500)&&!flightResultFresh(1501));
    // A 1 Hz recognizer publishes each result 1000ms after capture. Its lease
    // must cover the next inference; retransmission itself cannot renew it.
    for(int now=1000;now<6000;now+=50){
        int lastPublished=(now/1000)*1000;
        assert(flightResultFresh(lastPublished-(lastPublished-1000)));
        assert(flightResultFresh(now-lastPublished));
    }
    assert(!flightResultFresh(6501-5000)); // No new result: expire despite periodic sends.
    assert(commandProtocolSelfTest());
    std::cout<<"PASS: gestures, directions, reset, invalid coordinates, original WeAct parser and CRC\n";
}
