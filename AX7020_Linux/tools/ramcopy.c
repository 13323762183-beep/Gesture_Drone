// Read only the transfer RAM excluded from Linux by mem=768M.
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/mman.h>
int main(int argc,char **argv){
    if(argc!=4)return 2;
    char *end;
    unsigned long addr=strtoul(argv[1],&end,0);if(*end)return 2;
    unsigned long size=strtoul(argv[2],&end,0);if(*end)return 2;
    if(addr!=0x38000000UL||!size||size>0x04000000UL)return 2;
    int fd=open("/dev/mem",O_RDONLY|O_SYNC);
    if(fd<0){perror("open memory");return 1;}
    void *data=mmap(NULL,size,PROT_READ,MAP_SHARED,fd,addr);
    if(data==MAP_FAILED){perror("map memory");close(fd);return 1;}
    FILE *out=fopen(argv[3],"wb");
    if(!out){perror("output");munmap(data,size);close(fd);return 1;}
    int ok=fwrite(data,1,size,out)==size;
    if(fclose(out))ok=0;
    munmap(data,size);close(fd);
    return ok?0:1;
}
