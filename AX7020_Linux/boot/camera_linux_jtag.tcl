set root [file normalize [file join [file dirname [info script]] ..]]
set previous [file normalize [file join $root .. AX7020_Gesture_Command_Package_20261104]]
set camera_bit [file join $root hardware design_1_wrapper.bit]
set ps_init [file join $root hardware ps7_init.tcl]
if {![file exists $camera_bit]} {set camera_bit [file join $previous deploy_uart design_1_wrapper.bit]}
if {![file exists $ps_init]} {set ps_init [file join $previous hw_platform ps7_init.tcl]}
connect -url tcp:127.0.0.1:3121
targets -set -nocase -filter {name =~ "APU*"}
rst -system
after 1000
fpga -file $camera_bit
targets -set -nocase -filter {name =~ "*A9*#0"}
catch {stop}
source $ps_init
ps7_init
ps7_post_config
dow $root/deploy/camera_bootstrap.elf
con
after 7000
stop
targets -set -nocase -filter {name =~ "APU*"}
configparams force-mem-access 1
if {[expr [mrd -value 0x30f00000]] != 0x43414d31} {error "Camera initialization failed; inspect UART before Linux boot"}
puts "CAMERA_DMA_RESERVED_READY"
dow -data $root/boot/uboot.bin 0x04000000
dow -data $root/boot/camera_linux.dtb 0x00100000
dow -data $root/boot/image.ub 0x10000000
targets -set -nocase -filter {name =~ "*A9*#0"}
rwr pc 0x04000000
con
puts "UBOOT_STARTED_WITH_CAMERA_RUNNING"
disconnect
exit
