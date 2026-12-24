"""Local-only bridge to the same catalog and normalizer as the offline command."""
import zipfile,io,base64,json, sys, re, secrets, tempfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT/'scripts'))
import normalize_design as n

from build import HOME, build
OUT=HOME/'BOM'

def profile_path(uid):
    if not re.fullmatch(r'[0-9a-fA-F-]{8,80}',uid):
        raise ValueError("原理图编号无效")
    return HOME/'projects'/(uid+'.json')


def load_policy(uid,minimum,lib):
    return n.policy.configure(n.policy.read(profile_path(uid)),lib,minimum)


def set_profile(uid,profile):
    path=profile_path(uid)
    options=n.policy.read(path)
    for field in ('preferred','minimum'):
        options.pop(field,None)
    options['profile']=profile
    active=n.policy.configure(options,n.catalog())
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=path.parent,delete=False) as f:
        json.dump(options,f,ensure_ascii=False,indent=2)
    Path(f.name).replace(path)
    return active


def plan(data,schematic,minimum,stage):
    if not re.fullmatch(r'[0-9a-fA-F-]{8,80}',schematic): raise ValueError('原理图编号无效')
    if minimum not in ('0201','0402','0603','0805') or stage not in ('preview','verify'):
        raise ValueError('参数无效')
    with tempfile.TemporaryDirectory() as tmp:
        snapshot=Path(tmp)/'snapshot.epro2'
        # Live exports can include removed primitives. Resolve each document separately.
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names=[i for i in archive.infolist() if i.filename.lower().endswith('.epru')]
            if len(names)!=1 or names[0].file_size>256*1024**2: raise ValueError('工程快照格式或大小不支持')
            text=archive.read(names[0]).decode('utf-8-sig')
        active={}
        doc=0
        for i,line in enumerate(text.splitlines()):
            if not line.strip(): continue
            h=json.loads(line.partition('||')[0])
            if h['type']=='DOCHEAD': doc+=1
            key=(doc,h['type'],h.get('id',i))
            if line.endswith('|||'): active.pop(key,None)
            else: active[key]=line
        with zipfile.ZipFile(snapshot,'w') as out:
            out.writestr('active.epru','\n'.join(active.values())+'\n')
        rows,project=n.read_input(snapshot)
    rows=[r for r in rows if project.pages[r['_id'][0]]['schematic']==schematic]
    if not rows:
        raise ValueError('快照未包含当前图页，请保存后重试')
    lib=n.catalog()
    n.design_defaults.check_caps(n.design_defaults.DEFAULT_CAPS,lib)
    config=load_policy(schematic,minimum,lib)
    groups,audit,_=n.normalize(rows,lib,minimum,config)
    items=[]
    refs=set()
    for row,a in zip(rows,audit):
        page,pid=row['_id']
        ref=a['位号']
        if not ref or ref.upper() in refs or '?' in ref:
            raise ValueError('请先完成位号标注或解决重号 '+ref)
        refs.add(ref.upper())
        raw=row['_raw']
        patch={}
        if a['ERP_ID'] and a['处理']!='一致':
            patch={k:a[k] for k in ('ERP_ID','规格型号')}
            old=lib.get(a['原自用料号'])
            new=lib[a['ERP_ID']]
            if (old and old['Value']==raw.get('Name') and old['Value']!=new['Value']
                and new['品种简称']==old['品种简称'] and new['品种简称'] in ('R','C')):
                patch['Name']=new['Value']
        items.append(dict(page=page,pid=pid,ref=ref,patch=patch,
            check={k:raw.get(k,'') for k in ('Value','Name','ERP_ID','规格型号','Footprint') if k not in ('Value','Name') or k in raw}))
    pending=[a for a in audit if a['处理']=='待核']
    changes=sum(bool(i['patch']) for i in items)
    if stage=='verify' and changes:
        raise ValueError('保存后仍有变更，请查看预览备份并复核')
    folder=OUT/schematic/(datetime.now().strftime('%Y%m%d-%H%M%S-')+secrets.token_hex(3)+'-'+stage)
    folder.mkdir(parents=True,mode=0o700)
    (folder/('写前备份.epro2' if stage=='preview' else '写后快照.epro2')).write_bytes(data)
    n.write_table(folder/'变更对照.csv',audit,list(audit[0]))
    n.write_table(folder/'待核清单.csv',pending,list(audit[0]))
    n.write_table(folder/('已关联设计BOM.csv' if pending else '设计BOM.csv'),groups,
        ['分组','品名','ERP_ID','位号','Value','规格型号','封装','标准尺寸','装配','设计数量','实装数量','工艺提示'])
    n.policy.report(folder,config,audit,lib,n.write_table)
    summary=n.policy.summary(config,audit)+f'\n共 {len(items)} 个位号 · 更新 {changes} · 待核 {len(pending)} · 已关联 {sum(g["设计数量"] for g in groups)}'
    conflicts=[r['位号'] for r in audit if n.policy.conflict(r)]
    if conflicts:
        summary+='\n冲突项禁止写回，详见策略冲突.csv。' + ', '.join(conflicts[:6])
    if n.smt_summary(audit): summary+='\n'+n.smt_summary(audit)
    if pending: summary+='\n待核保留原属性，不计入设计 BOM。'
    return dict(items=items,policy=config,summary=summary,folder=str(folder),schematic=schematic)

class Handler(BaseHTTPRequestHandler):
    def reply(self,obj,status=200):
        data=json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Access-Control-Allow-Origin','*')
        self.send_header('Access-Control-Allow-Headers','Content-Type, X-PartsDesk')
        self.send_header('Access-Control-Allow-Methods','POST, OPTIONS')
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_OPTIONS(self):
        self.reply({})
    def do_POST(self):
        if not secrets.compare_digest(self.headers.get('X-PartsDesk','').encode(),self.server.key.encode()):
            return self.reply({'error':'扩展与本地服务配对不一致'},403)
        try:
            if self.path=='/ready':
                return self.reply({'ready':True})
            setting=re.fullmatch(r'/profile/([0-9a-fA-F-]{8,80})/(default|standard|hand|smt|dense|0201|0402|0603|0805)',self.path)
            if setting:
                self.body()
                uid,action=setting.groups()
                config=(load_policy(uid,action,n.catalog()) if action in n.rules.MINIMUMS
                        else set_profile(uid,action))
                return self.reply({"policy":config,"path":str(profile_path(uid))})
            match=re.fullmatch(r'/(preview|verify)/([0-9a-fA-F-]{8,80})/(0201|0402|0603|0805)',self.path)
            if not match: raise ValueError('无效接口')
            stage,uid,minimum=match.groups()
            data=base64.b64decode(self.body(),validate=True)
            if len(data)>64*1024**2: raise ValueError('超过 64 MB')
            result=plan(data,uid,minimum,stage)
        except Exception as e:
            return self.reply({'error':str(e)[:350]})
        self.reply(result)
    def body(self):
        limit=86*1024**2
        if self.headers.get('Transfer-Encoding','').lower()=='chunked':
            buf=bytearray()
            while True:
                size=int(self.rfile.readline(64).split(b';')[0],16)
                if not 0<=size<=limit-len(buf): raise ValueError('文件过大')
                if not size: return buf
                buf.extend(self.rfile.read(size))
                if self.rfile.read(2)!=b'\r\n': raise ValueError('数据不完整')
        size=int(self.headers.get('Content-Length','0'))
        if not 0<size<=limit: raise ValueError('无效长度')
        return self.rfile.read(size)
    def setup(self):
        super().setup()
        self.connection.settimeout(25)

if __name__=='__main__':
    with HTTPServer(('127.0.0.1',18643),Handler) as server:
        server.key=build()
        print('扩展位置',HOME/'PartsDesk.eext','输出位置',OUT,flush=True)
        print('PartsDesk 已就绪。请在原理图的物料规范化菜单运行，关闭此窗口停止服务。',flush=True)
        server.serve_forever()
