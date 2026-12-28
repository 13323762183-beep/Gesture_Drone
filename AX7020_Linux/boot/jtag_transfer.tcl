# Transfer into physical RAM excluded from Linux by mem=768M.
if {$argc != 1} {error "usage: jtag_transfer.tcl file"}
set source [file normalize [lindex $argv 0]]
if {[file size $source] > 0x04000000} {error "transfer exceeds 64MB staging area"}
connect -url tcp:127.0.0.1:3121
targets -set -nocase -filter {name =~ "APU*"}
configparams force-mem-access 1
dow -data $source 0x38000000
puts "TRANSFER_READY_AT_0x38000000"
disconnect
exit
