#pragma once
#include <termios.h>
#include <fcntl.h>
#include <unistd.h>
// rdinit=/bin/sh has no foreground job group; consume Ctrl+C explicitly.
class LiveConsole {
    termios saved={};int flags=-1;bool terminal=false;
public:
    LiveConsole(){
        flags=fcntl(STDIN_FILENO,F_GETFL);
        if(flags>=0)fcntl(STDIN_FILENO,F_SETFL,flags|O_NONBLOCK);
        terminal=tcgetattr(STDIN_FILENO,&saved)==0;
        if(terminal){auto t=saved;t.c_lflag&=~(ICANON|ISIG|ECHO);t.c_cc[VMIN]=0;t.c_cc[VTIME]=0;tcsetattr(STDIN_FILENO,TCSANOW,&t);}
    }
    bool stopRequested(){char b[64];ssize_t n;bool stop=false;while((n=read(STDIN_FILENO,b,sizeof(b)))>0)for(ssize_t i=0;i<n;i++)if(b[i]==3)stop=true;return stop;}
    ~LiveConsole(){if(terminal)tcsetattr(STDIN_FILENO,TCSANOW,&saved);if(flags>=0)fcntl(STDIN_FILENO,F_SETFL,flags);}
};
