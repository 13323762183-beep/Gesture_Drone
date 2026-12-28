/* Reuses the existing ALINX camera/display drivers. Initialization only; no flight link. */
#include "xparameters.h"
#include "xil_cache.h"
#include "xil_io.h"
#include "xil_printf.h"
#include "xiicps.h"
#include "xgpio.h"
#include "sleep.h"
#include "ov5640.h"
#include "i2c/PS_i2c.h"
#include "display_ctrl/display_ctrl.h"
#include <string.h>
#define FRAME_BASE 0x30000000U
#define FRAME_STEP 0x00400000U
#define FRAME_BYTES (1280U*720U*3U)
static DisplayCtrl display;
static XAxiVdma output,capture;
static XIicPs i2c;
static XGpio gpio;
static int fail(const char* stage,int rc){xil_printf("CAMERA_ERROR %s rc=%d\r\n",stage,rc);return 1;}
int main(void){
    u8 high=0,low=0;u8* frames[DISPLAY_NUM_FRAMES];int rc,i;
    Xil_DCacheDisable();
    Xil_Out32(0x30f00000,0);
    xil_printf("CAMERA_BOOTSTRAP_START DDR=0x30000000 single RGB888\r\n");
    if((rc=i2c_init(&i2c,XPAR_XIICPS_0_DEVICE_ID,100000)))return fail("i2c",rc);
    if((rc=XGpio_Initialize(&gpio,XPAR_CMOS_RST_DEVICE_ID)))return fail("gpio",rc);
    XGpio_SetDataDirection(&gpio,1,0);
    XGpio_DiscreteWrite(&gpio,1,2);usleep(500000);
    XGpio_DiscreteWrite(&gpio,1,0);usleep(500000);
    XGpio_DiscreteWrite(&gpio,1,1);usleep(500000);
    if((rc=ov5640_read(&i2c,0x300a,&high)))return fail("chip high",rc);
    if((rc=ov5640_read(&i2c,0x300b,&low)))return fail("chip low",rc);
    xil_printf("CAMERA_ID %02x%02x\r\n",high,low);
    if(high!=0x56 || low!=0x40)return fail("chip ID",-1);
    if((rc=sensor_init(&i2c)))return fail("sensor",rc);
    for(i=0;i<DISPLAY_NUM_FRAMES;i++){
        frames[i]=(u8*)FRAME_BASE;
    }
    memset(frames[0],0,FRAME_BYTES);
    XAxiVdma_Config* config=XAxiVdma_LookupConfig(XPAR_AXIVDMA_0_DEVICE_ID);
    if(!config)return fail("display config",-1);
    if((rc=XAxiVdma_CfgInitialize(&output,config,config->BaseAddress)))return fail("display DMA",rc);
    if((rc=DisplayInitialize(&display,&output,XPAR_VTC_0_DEVICE_ID,XPAR_AXI_DYNCLK_0_BASEADDR,frames,1280*3)))return fail("display init",rc);
    if((rc=DisplayStart(&display)))return fail("display start",rc);
    if((rc=XAxiVdma_StartParking(&output,0,XAXIVDMA_READ)))return fail("display parking",rc);
    config=XAxiVdma_LookupConfig(XPAR_AXIVDMA_1_DEVICE_ID);
    if(!config || config->MaxFrameStoreNum!=1)return fail("capture config",-1);
    if((rc=XAxiVdma_CfgInitialize(&capture,config,config->BaseAddress)))return fail("capture DMA",rc);
    XAxiVdma_DmaSetup setup;memset(&setup,0,sizeof(setup));
    setup.VertSizeInput=720;setup.HoriSizeInput=1280*3;setup.Stride=1280*3;
    setup.EnableCircularBuf=1;setup.EnableFrameCounter=0;setup.EnableSync=1;setup.PointNum=1;
    setup.FrameStoreStartAddr[0]=FRAME_BASE;
    if((rc=XAxiVdma_DmaConfig(&capture,XAXIVDMA_WRITE,&setup)))return fail("capture format",rc);
    if((rc=XAxiVdma_DmaSetBufferAddr(&capture,XAXIVDMA_WRITE,setup.FrameStoreStartAddr)))return fail("capture buffers",rc);
    XAxiVdma_FrameCounter counter;memset(&counter,0,sizeof(counter));
    counter.ReadFrameCount=1;counter.WriteFrameCount=1;
    if((rc=XAxiVdma_SetFrameCounter(&capture,&counter)))return fail("frame counter",rc);
    XAxiVdma_IntrEnable(&capture,0x1000,XAXIVDMA_WRITE);
    if((rc=XAxiVdma_DmaStart(&capture,XAXIVDMA_WRITE)))return fail("capture start",rc);
    sleep(2);
    xil_printf("CAMERA_READY S2MM=%08x MM2S=%08x\r\n",Xil_In32(0x43010034),Xil_In32(0x43000004));
    Xil_Out32(0x30f00004,1280);Xil_Out32(0x30f00008,720);Xil_Out32(0x30f0000c,1280*3);
    Xil_Out32(0x30f00000,0x43414d31);
    for(;;)usleep(100000);
}
