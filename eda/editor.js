"use strict";
var edaEsbuildExportName = (() => {
 let running=false
 async function request(path,body="ready"){
  let res
  try {
   res=await eda.sys_ClientUrl.request("http://127.0.0.1:18643/"+path,"POST",body,
     {headers:{"X-PartsDesk":"__LOCAL_KEY__","Content-Type":"text/plain"}})
  } catch(e){throw Error("请启动 eda/service.py 并开启扩展外部交互权限。"+e.message)}
  const obj=await res.json()
  if(obj.error)throw Error(obj.error)
  return obj
 }
 async function snapshot(info,minimum,stage){
  const f=await eda.sys_FileManager.getProjectFile("PartsDesk",undefined,"epro2")
  if(!f||f.size>64*1024*1024)throw Error("无法导出工程，请检查下载工程权限和文件大小（64 MB 以内）")
  const b=new Uint8Array(await f.arrayBuffer()),chunks=[]
  for(let i=0;i<b.length;i+=24576)chunks.push(btoa(String.fromCharCode(...b.subarray(i,i+24576))))
  return request(stage+"/"+info.uuid+"/"+minimum,chunks.join(""))
 }
 async function activate(uuid){
  const tab=await eda.dmt_EditorControl.openDocument(uuid)
  if(!tab||!await eda.dmt_EditorControl.waitForDocumentReady(tab))throw Error("图页打开失败")
  await eda.dmt_EditorControl.activateDocument(tab)
 }
 const netlist=async()=>JSON.parse(await eda.sch_Netlist.getNetlist()).components
 function check(plan,net,applied=false){
  const parts=new Map(Object.values(net).map(c=>[c.props.Designator,c.props]))
  if(parts.size!==plan.items.length||parts.size!==Object.keys(net).length)throw Error("网表位号范围与快照不一致，请保存完整原理图并检查重号")
  for(const {ref,check,patch} of plan.items){
   const props=parts.get(ref)
   for(const [k,v] of Object.entries(applied?{...check,...patch}:check)){
    if(!props||String(props[k==="Footprint"?"FootprintName":k]??"").trim()!==v)
      throw Error(ref+" "+k+" 回读不一致，请先保存所有图页再重试")
   }
  }
 }
 async function components(page,list){
  await activate(page)
  const cc=await eda.sch_PrimitiveComponent.getAll("part",false)
  const refs=new Map(cc.map(c=>[c.getState_PrimitiveId(),c.getState_Designator()]))
  if(list.some(i=>refs.get(i.pid)!==i.ref))throw Error("图元与位号不一致，停止写入")
 }
 async function processDesign(minimum,preview,confirm){
  if(running)throw Error("规范化正在进行中")
  running=true
  let backup=""
  try{
   const info=await eda.dmt_Schematic.getCurrentSchematicInfo()
   if(!info?.page?.length)throw Error("请打开需要规范化的原理图")
   if(!(await request("ready")).ready)throw Error("本地服务未启动")
   const pages=info.page.map(p=>p.uuid)
   for(const page of pages)await activate(page)
   const plan=await snapshot(info,minimum,"preview")
   backup=plan.folder
   const before=await netlist()
   check(plan,before)
   const changes=plan.items.filter(i=>i.patch.ERP_ID)
   const batches=new Map()
   for(const page of pages){
    const list=changes.filter(i=>i.page===page)
    if(list.length){await components(page,list);batches.set(page,list)}
   }
   if(changes.some(i=>!batches.has(i.page)))throw Error("图页不匹配")
   const sample=changes.sort((a,b)=>Number(!!b.check.ERP_ID)-Number(!!a.check.ERP_ID)).slice(0,5)
    .map(i=>i.ref+"  "+(i.check.ERP_ID||"未关联")+" → "+i.patch.ERP_ID).join("\n")
   const title=(info.parentBoardName||"")+" / "+info.name
   const message=title+"\n"+plan.summary+"\n"+sample+"\n备份、明细和设计 BOM\n"+backup
   if(preview||!changes.length)return message+"\n未写入。"
   if(!await confirm(message+"\n将保存涉及的图页。请确保已保存其他修改，执行中不要操作工程。"))return "已取消，未写入。\n"+backup
   const current=await eda.dmt_Schematic.getCurrentSchematicInfo()
   if(current?.uuid!==info.uuid||current.parentProjectUuid!==info.parentProjectUuid)throw Error("当前工程已切换")
   const active=await request("profile/"+info.uuid+"/"+minimum)
   if(JSON.stringify(active.policy)!==JSON.stringify(plan.policy))throw Error("项目策略已改变，请重新预览")
   const live=await netlist()
   check(plan,live)
   if(JSON.stringify(live)!==JSON.stringify(before))throw Error("预览后网表已变化，请重试")
   for(const [page,list] of batches){
    await components(page,list)
    for(const {pid,ref,patch} of list){
     const {Name,ERP_ID,规格型号}=patch
     const result=await eda.sch_PrimitiveComponent.modify(pid,{otherProperty:{ERP_ID,规格型号},...(Name?{name:Name}:{})})
     if(!result)throw Error(ref+" 写入失败")
    }
    if(await eda.sch_Document.save()===false)throw Error("图页保存失败")
   }
   const after=await netlist()
   check(plan,after,true)
   for(const [id,c] of Object.entries(before)){
    if(JSON.stringify(c.pinInfoMap)!==JSON.stringify(after[id]?.pinInfoMap))throw Error("引脚连接变化，请检查备份")
   }
   const final=await snapshot(info,minimum,"verify")
   check(final,after)
   return title+"\n已更新 "+changes.length+" 个位号，回读通过。\n"+final.summary+"\n设计 BOM 和待核清单\n"+final.folder+"\n写前备份\n"+backup
  }catch(e){throw Error(e.message+(backup?"\n请检查工程状态，写前备份位于\n"+backup:""))}
  finally{running=false}
 }
 function confirm(message){
  return new Promise(resolve=>eda.sys_Dialog.showConfirmationMessage(message,"物料规范化","写回并保存","取消",resolve))
 }
 async function start(minimum,preview=false){
  try{
   const message=await processDesign(minimum,preview,confirm)
   await eda.sys_Dialog.showInformationMessage(message,"物料规范化")
   return {ok:true,message}
  }
  catch(e){await eda.sys_Dialog.showInformationMessage(e.message,"物料规范化未完成");return {ok:false,message:e.message}}
 }
 async function chooseProfile(profile,label){
  try{
   if(running)throw Error("请先完成当前规范化")
   const info=await eda.dmt_Schematic.getCurrentSchematicInfo()
   if(!info?.uuid)throw Error("请先打开原理图")
   const msg=(info.parentBoardName||"")+" / "+info.name+"\n"+label+
    "\n将替换此原理图的最小和优先封装设置，保留禁用料号、电容规则及复用开关。相同 UUID 的副本共享设置。"
   if(!await new Promise(resolve=>eda.sys_Dialog.showConfirmationMessage(msg,"保存项目策略","保存并预览","取消",resolve)))return
   const now=await eda.dmt_Schematic.getCurrentSchematicInfo()
   if(running||now?.uuid!==info.uuid||now.parentProjectUuid!==info.parentProjectUuid)throw Error("当前工程已切换或正在处理")
   await request("profile/"+info.uuid+"/"+profile)
   return start("0201",true)
  }catch(e){await eda.sys_Dialog.showInformationMessage(e.message,"项目策略")}
 }
 return {activate:()=>{},
  standard:()=>chooseProfile("standard","通用研发 · 最小 0402"),
  hand:()=>chooseProfile("hand","手工焊接 · 最小 0603"),
  smt:()=>chooseProfile("smt","SMT 量产 · 最小 0402"),
  dense:()=>chooseProfile("dense","高密度 · 优先 0201，需 SMT"),
  compatible:()=>chooseProfile("default","兼容模式 · 允许 0201，优先 0402"),
  normalize:()=>start("0201"),preview:()=>start("0201",true),min0402:()=>start("0402"),
  min0603:()=>start("0603"),min0805:()=>start("0805")}
})()
