from vlaptop.fleet import Fleet
from test_fleet import ADMIN, provision, grant

def test_real_durable_workspace_controls(tmp_path):
    f=Fleet(tmp_path,ADMIN)
    seat=provision(f,"workspace")
    op,observer,other=grant(f,seat),grant(f,seat,"observer","watch"),grant(f,provision(f,"other"))
    def call(path, body, g=op):
        return f.dispatch("POST",path,body,g["token"])
    def control(ident, **body):
        return call("/v2/seat/control",{"operation_id":ident,**body})
    assert call("/v1/screen/type",{"text":"HELLO WORLD","click_first":False,"operation_id":"type"})[1]["ok"]
    assert control("select",action="select",nx=12/320,ny=40/184,end_nx=32/320,end_ny=40/184)[1]["ok"]
    assert call("/v1/screen/type",{"text":"BYE","click_first":False,"operation_id":"replace"})[1]["ok"]
    sense=call("/v1/vcomp/sense",{})[1]
    assert sense["field"]=="BYE WORLD"
    status,first=control("back",action="key",key="Backspace")
    assert status==200
    assert control("back",action="key",key="Backspace")[1]==first
    assert call("/v1/vcomp/sense",{})[1]["field"]=="BY WORLD"
    assert control("move",action="move",nx=.7,ny=.5)[1]["ok"]
    assert control("bad",action="select",nx=.1,ny=.1,end_nx=.8,end_ny=.8)[0]==400
    assert control("badkey",action="key",key="Enter")[0]==400
    assert call("/v2/seat/control",{"action":"focus","target":"Field"})[0]==400
    assert call("/v2/seat/control",{"action":"key","key":"Delete","operation_id":"deny"},observer)[0]==403
    assert not call("/v1/vcomp/sense",{},other)[1]["field"]
    f=Fleet(tmp_path,ADMIN)
    assert call("/v1/vcomp/sense",{})[1]["field"]=="BY WORLD"
    assert control("back",action="key",key="Backspace")[1]==first
    assert control("console",action="focus",target="Console")[1]["ok"]
    assert call("/v1/screen/type",{"text":"\n".join("row"+str(i) for i in range(30)),"click_first":False,"operation_id":"output"})[1]["ok"]
    assert control("scroll",action="scroll",lines=5)[1]["workspace"]["console_offset"]==5
    assert control("scroll-down",action="scroll",lines=-5)[1]["workspace"]["console_offset"]==0
    assert control("scope",action="focus",target="Native Desktop")[0]==400
