"""Disable Linux PL drivers so the existing camera/HDMI hardware can stay configured."""
import struct
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def prepare(data):
    header=list(struct.unpack('>10I',data[:40]));assert header[0]==0xd00dfeed
    strings=bytearray(data[header[3]:header[3]+header[8]])
    def string(offset):return bytes(strings[offset:]).split(b'\0',1)[0].decode()
    status_offset=bytes(strings).find(b'status\0')
    if status_offset<0:status_offset=len(strings);strings.extend(b'status\0')
    pos=header[2];stack=[];tokens=[];disabled=[]
    while True:
        start=pos;kind=struct.unpack_from('>I',data,pos)[0];pos+=4
        if kind==1:
            end=data.index(0,pos);name=data[pos:end].decode();pos=(end+4)&~3
            node={'name':name,'tokens':[],'properties':{},'children':[]}
            if stack:stack[-1]['children'].append(node)
            else:root=node
            stack.append(node)
        elif kind==3:
            length,offset=struct.unpack_from('>II',data,pos);pos+=8
            value=data[pos:pos+length];pos=(pos+length+3)&~3
            stack[-1]['properties'][string(offset)]=(offset,value)
        elif kind==2:stack.pop()
        elif kind==9:break
        elif kind!=4:raise ValueError(kind)
    def pad(value):return value+b'\0'*((-len(value))%4)
    serial1_offset=bytes(strings).find(b'serial1\0')
    if serial1_offset<0:serial1_offset=len(strings);strings.extend(b'serial1\0')
    serial0_offset=bytes(strings).find(b'serial0\0')
    if serial0_offset<0:serial0_offset=len(strings);strings.extend(b'serial0\0')
    uart0_path=[];uart1_path=[]
    def find_uart(node,parent):
        path=parent+'/'+node['name'];reg=node['properties'].get('reg',(0,b''))[1]
        if len(reg)>=4 and struct.unpack_from('>I',reg)[0]==0xe0000000:uart0_path.append(path)
        if len(reg)>=4 and struct.unpack_from('>I',reg)[0]==0xe0001000:uart1_path.append(path)
        for child in node['children']:find_uart(child,path.rstrip('/'))
    find_uart(root,'');assert len(uart0_path)==len(uart1_path)==1,'Expected PS UART0 and console UART1'
    def pack_node(node,parent):
        path=parent+'/'+node['name'];properties=node['properties'];reg=properties.get('reg',(0,b''))[1]
        address=struct.unpack_from('>I',reg)[0] if len(reg)>=4 else 0
        compatible=properties.get('compatible',(0,b''))[1]
        if address==0xe0000000:properties['status']=(status_offset,b'okay\0')
        if path=='/aliases':
            properties['serial1']=(serial1_offset,uart0_path[0].encode()+b'\0')
            properties['serial0']=(serial0_offset,uart1_path[0].encode()+b'\0')
        if 0x40000000<=address<0x80000000 or b'xlnx,drm' in compatible or b'xlnx,pl-disp' in compatible:
            properties['status']=(status_offset,b'disabled\0');disabled.append(path)
        output=struct.pack('>I',1)+pad(node['name'].encode()+b'\0')
        for offset,value in properties.values():output+=struct.pack('>III',3,len(value),offset)+pad(value)
        for child in node['children']:output+=pack_node(child,path.rstrip('/'))
        return output+struct.pack('>I',2)
    tree=pack_node(root,'')+struct.pack('>I',9)
    reserve=data[header[4]:header[2]]
    header[4]=40;header[2]=40+len(reserve);header[3]=header[2]+len(tree)
    header[8]=len(strings);header[9]=len(tree);header[1]=header[3]+len(strings)
    assert disabled,'Expected existing PL hardware nodes'
    return struct.pack('>10I',*header)+reserve+tree+strings,disabled

if __name__=='__main__':
    result,disabled=prepare((ROOT/'boot/system.dtb').read_bytes())
    (ROOT/'boot/camera_linux.dtb').write_bytes(result)
    assert prepare(result)[0]==result
    print('Disabled PL drivers:',disabled)
