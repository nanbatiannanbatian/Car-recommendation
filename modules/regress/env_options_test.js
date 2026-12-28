// env_options_test.js — 全环境项测试：遍历11项用车条件的每个选项，验证「确实生效 + 结果没问题」
// 由 midsuv_full_regress.py 调用。退出码0=全过。
// 覆盖用户要求：每个环境的修改是不是起效果，结果有没有问题。
const fs=require('fs');
const pagePath=process.argv[2];
const html=fs.readFileSync(pagePath,'utf8');
const scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]).join('\n');

const els={};
function mkEl(id){return {id,innerHTML:'',value:'',style:{},addEventListener(){},appendChild(){},
  classList:{add(){},remove(){}},querySelectorAll(){return [];},querySelector(){return mkEl('sub');},
  getAttribute(){return null;},setAttribute(){}};}
global.document={getElementById(id){return els[id]||(els[id]=mkEl(id));},
  createElement(){return mkEl('dyn');},querySelectorAll(){return [];},querySelector(){return mkEl('q');}};
global.window=global;
['pLow','pHigh','wEnergy'].forEach(id=>els[id]=mkEl(id));
els.pLow.value='0'; els.pHigh.value='999'; els.wEnergy.value='100';
els.bodyFilter=mkEl('bodyFilter'); els.bodyFilter.value='ALL';

let pass=0, fail=[];
function ok(name,cond,msg){ if(cond){pass++;} else {fail.push(name+(msg?' :: '+msg:''));} console.log((cond?'PASS':'FAIL')+'  '+name+(msg?' :: '+msg:'')); }

const verify=`
;(function(){
  window.__F=FACTORS; window.__CARS=CARS; window.__adjust=adjust; window.__rangeCalc=rangeCalc;
  window.__compositeTier=compositeTier; window.__tco=tco;
  window.__recommendForm=recommendForm; window.__checkProfile=checkProfile;
  window.__verdicts=verdicts; window.__isPenaltyHard=isPenaltyHard;
  window.__fmtPt=fmtPt; window.__formNarrative=formNarrative;
})();
`;
eval(scripts + verify);
const ENV_FACTORS=window.__F, ENV_CARS=window.__CARS, ENV_adjust=window.__adjust, ENV_rangeCalc=window.__rangeCalc;
const ENV_tco=window.__tco, ENV_recommendForm=window.__recommendForm, ENV_checkProfile=window.__checkProfile;
const ENV_verdicts=window.__verdicts, ENV_isPenaltyHard=window.__isPenaltyHard;
const ENV_fmtPt=window.__fmtPt, ENV_formNarrative=window.__formNarrative;
const tcoFn=ENV_tco, recForm=ENV_recommendForm, chkProfile=ENV_checkProfile;

const base={};
for(const k of Object.keys(ENV_FACTORS)) base[k]=ENV_FACTORS[k].default;
// 设计为"中性/不调节"的选项（hint 明确写"不调节"/"默认"/"接近平衡点"）：
// 选中它们=回到基准，本就不应改变结果。白名单依据 FACTORS 的 hint 文案。
const NEUTRAL_OPTIONS=new Set(['hold_years=3to5']);
// 防滥用：白名单每项的实际 hint 必须含中性关键词，否则视为真 bug 用白名单掩盖
function hintOf(fid,v){const f=ENV_FACTORS[fid];const o=f.options.find(x=>x.v===v);return o?(o.hint||''):'';}
for(const key of NEUTRAL_OPTIONS){
  const [fid,v]=key.split('=');
  const h=hintOf(fid,v);
  ok(`中性白名单有据:${key}`, /不调节|默认|平衡点|无长途|按实际/.test(h), 'hint='+h);
}

// 车型池可能缺某能源（如 12-14 万轿车池只有纯电/插混）：补 4 台夹具，
// 保证「限牌/营运/极寒/形式结论」等断言不因池结构而假失败（夹具只进快照，不进页面表）。
const FIX_CARS=[
  {model:'夹具燃油',power:'ICE',price:13.0,product:78,fuelL100:7.5,cls:'轿车',body:'轿车',cons:null,kwh:null,consSrc:'事实库'},
  {model:'夹具油混',power:'HEV',price:13.5,product:80,fuelL100:4.5,cls:'轿车',body:'轿车',cons:null,kwh:null,consSrc:'事实库'},
  {model:'夹具插混',power:'PHEV',price:13.0,product:81,fuelL100:1.2,fuelDeprivedL100:4.8,cons:15.0,kwh:18,cls:'轿车',body:'轿车',consSrc:'事实库'},
  {model:'夹具增程',power:'EREV',price:14.0,product:80,fuelL100:1.1,fuelDeprivedL100:6.5,cons:16.0,kwh:30,cls:'轿车',body:'轿车',consSrc:'事实库'},
];
const TEST_CARS=ENV_CARS.concat(FIX_CARS);

function snapshot(cond){
  return TEST_CARS.map(c=>{
    const a=ENV_adjust(c,cond);
    const rc=ENV_rangeCalc(c,cond);
    const hard=a.hard.reduce((s,h)=>s+(h.pt||0),0);
    const soft=a.total-hard;
    const tc=(typeof tcoFn==='function')?tcoFn(c,cond):null;
    return {m:c.model,p:c.power,price:c.price,soft,hard,total:a.total,eff:rc?rc.range:null,cons:rc?rc.sceneCons:null,
            tco:tc?tc.tco8y:null,hardLabels:a.hard.map(h=>h.label)};
  });
}
const s0=snapshot(base);

// 1) 11项全部存在且结构完整
ok('用车条件项数=11', Object.keys(ENV_FACTORS).length===11, Object.keys(ENV_FACTORS).length+'');
for(const [fid,f] of Object.entries(ENV_FACTORS)){
  ok('条件结构完整:'+fid, Array.isArray(f.options)&&f.options.length>=2&&f.default&&f.options.some(o=>o.v===f.default));
}
// v10.79.0 P3 复核锁死：年里程默认档=10to15（贴近全国私家车年均约1.0~1.2万公里，原默认2万偏高）
ok('年里程默认档=10to15（v10.79.0）', ENV_FACTORS.annual_km.default==='10to15', ENV_FACTORS.annual_km.default);

// 2) 每个非默认选项都必须「起效果」：软分/硬条件/续航/电耗/TCO 至少之一变化
console.log('\n=== 每个选项影响力（变化车数: 软分/硬条件/续航/TCO）===');
const noEffect=[];
for(const [fid,f] of Object.entries(ENV_FACTORS)){
  for(const opt of f.options){
    if(opt.v===f.default) continue;  // 默认选项与基准相同，跳过
    const s=snapshot({...base,[fid]:opt.v});
    let cSoft=0,cHard=0,cEff=0,cTco=0,nan=0,badTier=0;
    for(let i=0;i<s0.length;i++){
      const A=s0[i],B=s[i];
      if(A.soft!==B.soft)cSoft++;
      if(A.hard!==B.hard||A.hardLabels.join()!==B.hardLabels.join())cHard++;
      if(A.eff!==B.eff)cEff++;
      if(A.tco!==B.tco)cTco++;
      if(!isFinite(B.soft)||!isFinite(B.hard)||!isFinite(B.total))nan++;
      if((B.eff!==null)&&(!isFinite(B.eff)||B.eff<0||B.eff>2000))nan++;
    }
    const key=fid+'='+opt.v;
    const isNeutral=NEUTRAL_OPTIONS.has(key);
    const effective=(cSoft+cHard+cEff+cTco)>0;
    console.log(`  ${fid.padEnd(14)} ${String(opt.v).padEnd(10)} 软${String(cSoft).padStart(2)} 硬${String(cHard).padStart(2)} 续航${String(cEff).padStart(2)} TCO${String(cTco).padStart(2)} ${isNeutral?'(设计为中性)':(effective?'':'⚠无效')}`);
    if(isNeutral){
      ok(`中性选项无影响:${key}`, !effective, `软${cSoft}/硬${cHard}/续航${cEff}/TCO${cTco}`);
    }else{
      ok(`生效:${key}`, effective, `软${cSoft}/硬${cHard}/续航${cEff}/TCO${cTco}`);
    }
    ok(`无NaN/越界:${key}`, nan===0, 'nan='+nan);
    if(!effective && !isNeutral) noEffect.push(key);
  }
}

// 3) 关键硬条件阈值正确（结果正确性）
console.log('\n=== 关键硬条件/调节阈值 ===');
// 夹具辅助函数：避免与引擎新增的 findHard(hard,keyword)（v10.82.0）同名而被 eval 覆盖
function findHardCars(cond,label){return snapshot(cond).filter(x=>x.hardLabels.some(l=>l.includes(label)));}
const noCharger=findHardCars({...base,home_charger:'none'},'无充电桩');
ok('无家充→纯电触发-15硬条件', noCharger.length>0&&noCharger.every(x=>x.p==='BEV')&&
   noCharger.every(x=>x.hard===-15), noCharger.length+'款');
// v10.53.0：单位可充电不触发无桩硬条件（此前一刀切 −15 会误杀这类用户）
const workChg=snapshot({...base,home_charger:'work'});
ok('单位可充电不触发无桩硬条件', workChg.filter(x=>x.p==='BEV').every(x=>x.hard===0), '');
const plate=findHardCars({...base,plate_limit:'yes'},'限牌');
ok('限牌→燃油/油混触发-8硬条件', plate.length>0&&plate.every(x=>x.p==='ICE'||x.p==='HEV')&&
   plate.every(x=>x.hard===-8), plate.length+'款');
const op=findHardCars({...base,operation:'yes'},'营运');
ok('营运→燃油/油混触发-10硬条件', op.length>0&&op.every(x=>x.p==='ICE'||x.p==='HEV')&&
   op.every(x=>x.hard===-10), op.length+'款');
const cold=snapshot({...base,winter_temp:'underm20'}).filter(x=>x.hardLabels.includes('极寒+低价纯电·谨慎'));
ok('极寒→低价纯电触发-12硬条件', cold.length>0&&cold.every(x=>x.p==='BEV'&&x.price!=null&&x.price<=15&&x.hard===-12), cold.length+'款');
const coldSwap=snapshot({...base,winter_temp:'underm20'}).filter(x=>x.hardLabels.includes('极寒·换电缓解'));
if(coldSwap.length) ok('极寒+换电→正分缓解而非-12', coldSwap.every(x=>x.p==='BEV'&&x.hard>0), coldSwap.length+'款');
else ok('极寒+换电→正分缓解而非-12（本页无换电车）', true, '0款');
// v10.79.0 P1 修复锁死：极寒下非换电纯电不再获得「换电优势」加分
// （≤15万仍−12硬条件；非换电且>15万或无价→零硬条件；旧代码 else 分支误给非换电中高价纯电+1.5）
const coldBevPlain=TEST_CARS.filter(c=>c.power==='BEV'&&c.swap!==true);
ok('极寒→非换电纯电：≤15万−12/其余零硬条件（不误加换电优势）', coldBevPlain.every(c=>{
  const a=ENV_adjust(c,{...base,winter_temp:'underm20'});
  const expect=(c.price!=null&&c.price<=15)?-12:0;
  return a.hard.reduce((s,h)=>s+(h.pt||0),0)===expect && !a.hard.some(h=>h.label.includes('换电'));
}), coldBevPlain.length+'款');
// v10.79.0 P2 复核锁死：短持有非换电纯电硬条件=−4（旧值−8，对齐2026流通协会保值率口径1.27pp与TCO残值修正）
const shortHoldBev=TEST_CARS.filter(c=>c.power==='BEV'&&c.swap!==true);
ok('短持有→非换电纯电−4硬条件（v10.79.0复核）', shortHoldBev.length>0&&shortHoldBev.every(c=>{
  const a=ENV_adjust(c,{...base,hold_years:'under3'});
  return a.hard.reduce((s,h)=>s+(h.pt||0),0)===-4 && a.hard.some(h=>h.label.includes('短持有'));
}), shortHoldBev.length+'款');
// over8 修复：纯电+1.0（hint承诺"纯电加分"，此前引擎漏实现）
const sOver8=snapshot({...base,hold_years:'over8'});
const bevOver8=sOver8.filter(x=>x.p==='BEV');
ok('over8→纯电软分+1.0(修复项)', bevOver8.length>0&&bevOver8.every(x=>Math.abs(x.soft-s0.find(a=>a.m===x.m).soft-1.0)<1e-6),
   bevOver8.length+'款纯电');

// 3b) v10.53.0 新前置条件的结果正确性
const sFleet=snapshot({...base,fleet:'second'});
ok('家庭增购→纯电软分+2.0', sFleet.filter(x=>x.p==='BEV').every(x=>Math.abs(x.soft-s0.find(a=>a.m===x.m).soft-2.0)<1e-6), '');
ok('家庭增购→燃油软分-1.0', sFleet.filter(x=>x.p==='ICE').every(x=>Math.abs(x.soft-s0.find(a=>a.m===x.m).soft+1.0)<1e-6), '');

// 3d) v10.82.0（BUG-181）：独立合成夹具锁死 JS 行为——正向换电缓解不是硬条件惩罚。
// 不依赖真实池里恰好有换电车型（避免空数组 every 假通过，也不以 JS↔Python 等价替代语义断言）。
console.log('\n=== 换电正向缓解 vs 硬条件惩罚（BUG-181）===');
const probeBase={model:'夹具纯电',power:'BEV',price:25,kwh:75,weight:1900,cd:0.25,area:2.5,
  cons:14,consSrc:'事实库',voltage:800,swap:false,body:'SUV',product:84};
const probeSwap={...probeBase,model:'夹具换电纯电',swap:true};
const reliefCases=[
  [{home_charger:'none'},'home_charger','无家充·换电缓解',2.5,'适配','换电3分钟补能、接近加油，无家充痛点大幅缓解',2.5],
  [{winter_temp:'underm20'},'winter_temp','极寒·换电缓解',1.5,'适配','换电站电池恒温15-30℃，冬季补能不挨冻、不受低温影响',0],
  [{hold_years:'under3'},'hold_years','短持有·换电合适',1.5,'适配','车电分离、无电池衰减与残值焦虑，二手更保值',3],
  [{long_trip_freq:'weekly',single_trip:'over500'},'single_trip','长途+换电缓解',1.0,'谨慎','高速换电站补能快（依赖站点覆盖）',-2],
];
for(const [patch,field,label,gain,lv,reason,total] of reliefCases){
  const cond={...base,...patch};
  const a=ENV_adjust(probeSwap,cond);
  const h=a.hard.find(x=>x.label===label);
  ok('换电缓解条目:'+label, !!h&&h.pt===gain&&h.downgrade===false&&!ENV_isPenaltyHard(h)&&
     a.hard.filter(ENV_isPenaltyHard).length===0, JSON.stringify(h));
  const v=a.verdicts[field]||[];
  ok('换电判定取实际分值:'+label+'（'+ENV_fmtPt(gain,1)+'）', v[0]===lv&&v[1]===label+'（'+ENV_fmtPt(gain,1)+'）：'+reason,
     JSON.stringify(v));
  ok('换电场景总分:'+label, Math.abs(a.total-total)<1e-9, a.total+' vs '+total);
}
ok('分值格式：正号/U+2212/零', ENV_fmtPt(2.5,1)==='+2.5'&&ENV_fmtPt(-15)==='−15'&&ENV_fmtPt(0)==='0', '');
{
  const a=ENV_adjust(probeBase,{...base,home_charger:'none'});
  ok('普通纯电无家充仍不建议 H1 −15', a.hard.length===1&&a.hard[0].pt===-15&&a.hard[0].downgrade&&
     ENV_isPenaltyHard(a.hard[0])&&a.total===-15&&JSON.stringify(a.verdicts.home_charger)===
     JSON.stringify(['不建议','无固定充电，纯电日常补能困难（硬条件H1 −15）']), JSON.stringify(a.verdicts.home_charger));
}
{
  const a=ENV_adjust(probeBase,{...base,winter_temp:'underm20'});
  ok('中高价非换电纯电极寒不冒领缓解', a.hard.length===0&&a.total===-1&&JSON.stringify(a.verdicts.winter_temp)===
     JSON.stringify(['谨慎','极寒纯电续航大幅打折，优先换电/大电池/热泵车型']), JSON.stringify(a.verdicts.winter_temp));
}
{
  const a=ENV_adjust(probeBase,{...base,hold_years:'under3'});
  const h=a.hard.find(x=>x.label.includes('短持有'));
  ok('普通纯电短持有仍惩罚 H3 −4（不是−8）', !!h&&h.pt===-4&&h.downgrade===true&&ENV_isPenaltyHard(h)&&
     a.total===-2.5&&JSON.stringify(a.verdicts.hold_years)===
     JSON.stringify(['不建议','短持有纯电折旧快（硬条件H3 −4）；换电车型车电分离除外']), JSON.stringify(a.verdicts.hold_years));
}
{
  const cond={...base,long_trip_freq:'weekly',single_trip:'over500'};
  const a=ENV_adjust(probeBase,cond);
  const h=a.hard.find(x=>x.label.includes('长途'));
  const rc=ENV_rangeCalc(probeBase,cond);
  ok('普通纯电长途不足仍惩罚 H4 −10', !!h&&h.pt===-10&&h.downgrade===true&&ENV_isPenaltyHard(h)&&
     a.total===-13&&a.verdicts.single_trip[0]==='不建议'&&a.verdicts.single_trip[1].includes('有效续航'+rc.range+'km')&&
     a.verdicts.single_trip[1].endsWith('km < 需求600km×0.75（硬条件H4 −10）'), JSON.stringify(a.verdicts.single_trip));
}
{
  const cond={...base,home_charger:'none'};
  const v=ENV_verdicts(probeSwap,cond);
  ok('直接调用未传hard：换电兼容回退', v.home_charger[0]==='适配'&&v.home_charger[1]==='无家充·换电缓解（+2.5）：换电3分钟补能、接近加油，无家充痛点大幅缓解', JSON.stringify(v.home_charger));
  const vp=ENV_verdicts(probeBase,cond,undefined,undefined,[]);
  ok('显式hard=[]不回退缓解/普通纯电仍不建议', vp.home_charger[0]==='不建议'&&vp.home_charger[1].includes('硬条件H1 −15'), JSON.stringify(vp.home_charger));
  const vh=ENV_verdicts(probeBase,{...base,hold_years:'under3'},undefined,undefined,[]);
  ok('显式hard=[]普通纯电短持有 H3 −4', vh.hold_years[0]==='不建议'&&vh.hold_years[1].includes('硬条件H3 −4')&&!vh.hold_years[1].includes('换电合适'), JSON.stringify(vh.hold_years));
}
{
  const c0={...base,home_charger:'none'};
  const mk=(swap,prefix)=>[0,1,2].map(i=>{const a=ENV_adjust({...probeBase,swap,model:prefix+i},c0);
    return {model:prefix+i,power:'BEV',composite:probeBase.product+a.total,adj:a.total,hard:a.hard,verdicts:a.verdicts};});
  const sf=ENV_recommendForm(mk(true,'换电'),c0).find(f=>f.power==='BEV');
  const pf=ENV_recommendForm(mk(false,'普通'),c0).find(f=>f.power==='BEV');
  ok('形式统计：3款换电硬条件惩罚车=0/不建议=0/正调节', !!sf&&sf.hard===0&&sf.bad===0&&sf.avg_adj>0, JSON.stringify(sf));
  ok('形式统计：3款普通纯电仍计硬条件=3/不建议=3', !!pf&&pf.hard===3&&pf.bad===3, JSON.stringify(pf));
  ok('形式结论：换电缓解不误报硬条件冲突', !!sf&&!ENV_formNarrative([sf],c0).includes('硬条件'), sf?ENV_formNarrative([sf],c0):'');
}

// 3c) 形式聚合结论 + 画像自检（回答「我这种条件适合哪种能源」）
const rowsLike=TEST_CARS.map(c=>{const a=ENV_adjust(c,base);return {model:c.model,power:c.power,
  composite:c.product+a.total,adj:a.total,hard:a.hard,verdicts:a.verdicts};});
const forms=recForm(rowsLike,base);
const ranked=forms.filter(f=>f.rank).sort((a,b)=>a.rank-b.rank);
ok('形式结论给出最适配且名次连续', ranked.length>0 && ranked.every((f,i)=>f.rank===i+1) &&
   ranked.some(f=>f.label==='最适配'), forms.map(f=>f.power+':'+f.avg+'/'+(f.rank||'-')+'/'+f.label).join(' '));
ok('薄样本形式标样本不足', forms.filter(f=>f.n<3).every(f=>f.label==='样本不足'), '');
const badProfile={...base,home_charger:'none',winter_temp:'underm20',long_trip_freq:'weekly',single_trip:'over500'};
ok('画像自检识别纯电无解组合', chkProfile(badProfile).some(w=>w.level==='warn'&&w.text.includes('无解')), '');
ok('默认画像自检无矛盾', chkProfile(base).length===0, chkProfile(base).length+'');

// 4) 极端组合下所有结果仍合法（无NaN、分数有限）
console.log('\n=== 极端组合稳健性 ===');
const combos=[
  {...base,home_charger:'none',winter_temp:'underm20',hold_years:'under3',long_trip_freq:'weekly',single_trip:'over500'},
  {...base,operation:'yes',plate_limit:'yes',highway_ratio:'over60',annual_km:'under5'},
  {...base,annual_km:'under10',long_trip_freq:'rare',hold_years:'over8',home_charger:'home'},
];
combos.forEach((c,i)=>{
  const s=snapshot(c);
  ok('极端组合'+i+'结果合法', s.every(x=>isFinite(x.soft)&&isFinite(x.hard)&&isFinite(x.total)&&
     (x.eff===null||(isFinite(x.eff)&&x.eff>=0))));
});

if(fail.length){console.error('\n失败 '+fail.length+' 项:');fail.forEach(f=>console.error('  '+f));process.exit(1);}
console.log('\nenv_options_test: '+pass+'/'+(pass+fail)+' 通过（11项×每选项全生效，结果无异常）');


