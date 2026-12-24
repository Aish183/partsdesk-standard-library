import io,sys,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'eda'))
import service
from design_project import encode

UID='ab123456'
def sample(value='47k',name='10k',duplicate=False,footprint='R0402'):
    stream=io.BytesIO()
    text=encode(dict(type='DOCHEAD',ticket=1),dict(docType='SCH_PAGE',uuid='sheet'))
    text+=encode(dict(type='META',ticket=2,id='META'),dict(schematic=UID,title='测试'))
    props=dict(Designator='R1',Name=name,Value=value,Footprint=footprint,
               ERP_ID='R.0402.10K.1P',规格型号='10kΩ 0402 ±1%')
    for part in (['e1','e2'] if duplicate else ['e1']):
        for i,(key,v) in enumerate(props.items(),3):
            text+=encode(dict(type='ATTR',ticket=i,id=part+str(i)),dict(parentId=part,key=key,value=v))
    text+='{"type":"LINE","ticket":20,"id":"old"}|||\n'
    with zipfile.ZipFile(stream,'w') as z:z.writestr('test.epru',text)
    return stream.getvalue()

class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings=patch.multiple(service,OUT=Path(tmp.name),HOME=Path(tmp.name))
        settings.start()
        self.addCleanup(settings.stop)
    def test_binding(self):
        data=sample()
        result=service.plan(data,UID,'0402','preview')
        self.assertEqual(result['items'][0]['patch'],dict(ERP_ID='R.0402.47K.1P',规格型号='47kΩ 0402 ±1%',Name='47k'))
        self.assertEqual((Path(result['folder'])/'写前备份.epro2').read_bytes(),data)
        self.assertNotIn('Name',service.plan(sample(name='上拉'),UID,'0402','preview')['items'][0]['patch'])
    def test_block(self):
        for data,uid,stage in [(sample(duplicate=True),UID,'preview'),(sample(),'deadbeef','preview'),(sample(),UID,'verify')]:
            with self.assertRaises(ValueError):service.plan(data,uid,'0402',stage)
    def test_minimum(self):
        self.assertFalse(service.plan(sample(),UID,'0603','preview')['items'][0]['patch'])
        self.assertFalse(service.plan(sample('10k'),UID,'0402','verify')['items'][0]['patch'])

    def test_smt(self):
        data=sample(footprint="R0201")
        result=service.plan(data,UID,"0201","preview")
        self.assertIn("0201 需 SMT",result["summary"])
        self.assertEqual(result["items"][0]["patch"]["ERP_ID"],"R.0201.47K.1P")
        self.assertIn("SMT",(Path(result["folder"])/"设计BOM.csv").read_text(encoding="utf-8-sig"))
        self.assertFalse(service.plan(data,UID,"0402","preview")["items"][0]["patch"])
