#include <windows.h>
#include <rxregsvc.h>
#include <aced.h>
#include <acedinpt.h>
#include <acdocman.h>
#include <dbents.h>
#include <dbdim.h>
#include <dbobjptr.h>
#include <dbhatch.h>
#include <dbidmap.h>
#include <dbsymtb.h>
#include <dbapserv.h>
#include <adslib.h>
#include <acedCmdNF.h>
#include <acutads.h>
#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <string>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <vector>

namespace {
std::wstring windowText(HWND h) {
    const int size = GetWindowTextLengthW(h);
    std::wstring value(static_cast<size_t>(size + 1), L'\0');
    const int read = GetWindowTextW(h, value.data(), size + 1);
    value.resize(read);
    return value;
}
std::wstring className(HWND h) {
    wchar_t name[80]{};
    GetClassNameW(h, name, 80);
    return name;
}
struct Panel {
    HWND editor{}, increase{}, decrease{};
    bool units{}, caption{};
    int matches{};
};
BOOL CALLBACK findField(HWND h, LPARAM arg) {
    auto &p = *reinterpret_cast<Panel *>(arg);
    if (!IsWindowVisible(h)) return TRUE;
    auto text = windowText(h);
    if (className(h) == L"Edit" && IsWindowEnabled(h)) p.editor = h;
    if (className(h) == L"Button" && IsWindowEnabled(h)) {
        auto kind = GetWindowLongPtrW(h,GWL_STYLE) & BS_TYPEMASK;
        if (kind == BS_AUTORADIOBUTTON || kind == BS_RADIOBUTTON) {
            if (text.find(L"增加") != std::wstring::npos) p.increase = h;
            if (text.find(L"减少") != std::wstring::npos) p.decrease = h;
        }
    }
    p.units |= text == L"(m)" || text == L"(M)" || text == L"（m）" || text == L"（M）";
    p.caption |= text.find(L"变化值") != std::wstring::npos;
    return TRUE;
}
BOOL CALLBACK findPanel(HWND h, LPARAM arg) {
    DWORD pid{};
    if (GetWindowThreadProcessId(h,&pid) != GetCurrentThreadId() || pid != GetCurrentProcessId()
        || !IsWindowVisible(h) || className(h) != L"#32770") return TRUE;
    Panel candidate;
    EnumChildWindows(h,findField,reinterpret_cast<LPARAM>(&candidate));
    if (candidate.units && candidate.caption && candidate.editor && candidate.increase && candidate.decrease) {
        auto &hit=*reinterpret_cast<Panel *>(arg);
        candidate.matches=hit.matches+1;
        hit=candidate;
    }
    return TRUE;
}
struct LevelEditor : AcEdInputContextReactor {
    std::wstring amount, original;
    bool positive{}, setting{}, observed{}, changed{}, priorPositive{};
    std::vector<AcDbObjectId> selected;
    void observe() {
        if (observed) return;
        Panel p;
        EnumThreadWindows(GetCurrentThreadId(),findPanel,reinterpret_cast<LPARAM>(&p));
        if (p.matches != 1) return;
        const bool inc=SendMessageW(p.increase,BM_GETCHECK,0,0)==BST_CHECKED;
        const bool dec=SendMessageW(p.decrease,BM_GETCHECK,0,0)==BST_CHECKED;
        if (inc==dec) return;
        original=windowText(p.editor);
        priorPositive=inc;
        if (setting) {
            changed=true;
            if (inc!=positive) SendMessageW(positive?p.increase:p.decrease,BM_CLICK,0,0);
            SendMessageW(p.editor,WM_SETTEXT,0,reinterpret_cast<LPARAM>(amount.c_str()));
        }
        observed=windowText(p.editor)==amount &&
            SendMessageW(positive?p.increase:p.decrease,BM_GETCHECK,0,0)==BST_CHECKED;
    }
    void beginGetPoint(const AcGePoint3d*,const ACHAR*,int,const ACHAR*) override {observe();}
    void beginSSGet(const ACHAR*,int,const ACHAR*,const ACHAR*,const AcArray<AcGePoint3d>&,const resbuf*) override {observe();}
    void endSSGet(Acad::PromptStatus status,const AcArray<AcDbObjectId>& ids) override {
        if(status==Acad::eNormal) for(int i=0;i<ids.length();++i) selected.push_back(ids[i]);
    }
};
std::wstring labelValue(AcDbEntity *e,int depth) {
    if(auto *text=AcDbText::cast(e)){
        AcString s;
        if(text->textString(s)==Acad::eOk) return s.kwszPtr();
        return {};
    }
    if(depth>5 || AcDbCurve::cast(e) || AcDbHatch::cast(e))return {};
    AcDbVoidPtrArray parts;
    if(e->explode(parts)!=Acad::eOk)return {};
    std::wstring value;
    for(int i=0;i<parts.length();++i){
        auto *child=static_cast<AcDbEntity*>(parts[i]);
        if(value.empty())value=labelValue(child,depth+1);
        delete child;
    }
    return value;
}
std::wstring label(AcDbObjectId id) {
    AcDbObjectPointer<AcDbEntity> e(id,AcDb::kForRead);
    if(e.openStatus()!=Acad::eOk)throw std::runtime_error("read elevation");
    auto result=labelValue(e.object(),0);
    if(result.empty())throw std::runtime_error("datum text");
    if(result.rfind(L"%%P",0)==0 || result.rfind(L"%%p",0)==0)result.replace(0,3,L"+");
    else if(!result.empty() && result[0]==L'\u00B1')result.replace(0,1,L"+");
    return result;
}
std::string utf8(const wchar_t* value) {
    if(!value || !*value)return {};
    int length=WideCharToMultiByte(CP_UTF8,0,value,-1,nullptr,0,nullptr,nullptr);
    std::string result(static_cast<size_t>(length),'\0');
    if(!WideCharToMultiByte(CP_UTF8,0,value,-1,result.data(),length,nullptr,nullptr))
        throw std::runtime_error("font name encoding");
    result.resize(length-1);
    return result;
}
void readDimension() {
    ACHAR handle[128]{}, file[MAX_PATH+256]{};
    if(acedGetString(Adesk::kFalse,L"\nDimension handle: ",handle,_countof(handle))!=RTNORM ||
       acedGetString(Adesk::kTrue,L"\nReadback path: ",file,_countof(file))!=RTNORM)return;
    std::ofstream rows(std::filesystem::path(file),std::ios::app);
    try {
        auto doc=acDocManager->curDocument();
        AcDbObjectId id;
        if(!doc || doc->database()->getAcDbObjectId(id,false,AcDbHandle(std::wcstoull(handle,nullptr,16)),0)!=Acad::eOk)
            throw std::runtime_error("dimension not found");
        AcDbObjectPointer<AcDbEntity> owner(id,AcDb::kForRead);
        if(owner.openStatus()!=Acad::eOk || std::wstring(owner->isA()->name())!=L"TDbDimension2")
            throw std::runtime_error("dimension type");
        struct Fragments {
            AcDbEntity* owner;
            AcDbVoidPtrArray parts;
            ~Fragments(){for(int i=0;i<parts.length();i++){
                auto child=static_cast<AcDbObject*>(parts[i]);
                if(child && child!=owner && child->objectId().isNull())delete child;
            }}
        } fragments{owner.object()};
        auto result=owner->explode(fragments.parts);
        if(result!=Acad::eOk || fragments.parts.isEmpty())throw std::runtime_error("native dimension display");
        for(int i=0;i<fragments.parts.length();++i){
            auto dimension=AcDbDimension::cast(static_cast<AcRxObject*>(fragments.parts[i]));
            if(!dimension)throw std::runtime_error("native dimension segment");
            AcDbObjectPointer<AcDbTextStyleTableRecord> style(dimension->dimtxsty(),AcDb::kForRead);
            if(style.openStatus()!=Acad::eOk)throw std::runtime_error("native dimension font");
            AcString name,primary,big;
            if(style->getName(name)!=Acad::eOk || style->fileName(primary)!=Acad::eOk ||
                style->bigFontFileName(big)!=Acad::eOk)throw std::runtime_error("font property");
            rows<<utf8(handle)<<'\t'<<i<<'\t'<<utf8(name.kwszPtr())<<'\t'<<utf8(primary.kwszPtr())<<'\t'
                <<utf8(big.kwszPtr())<<'\t'<<dimension->dimtxt()<<'\t'<<dimension->dimscale()<<'\t'<<style->xScale()<<std::endl;
        }
    }catch(const std::exception& problem){rows<<utf8(handle)<<"\tERROR\t"<<problem.what()<<std::endl;}
}
void editLevel() {
    try {
        auto *doc=acDocManager->curDocument();
        if(!doc)throw std::runtime_error("active drawing");
        HMODULE self{};
        GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           reinterpret_cast<LPCWSTR>(&editLevel),&self);
        wchar_t modulePath[MAX_PATH]{};
        GetModuleFileNameW(self,modulePath,MAX_PATH);
        std::ifstream settings(std::filesystem::path(modulePath).parent_path()/L"job.txt",std::ios::binary);
        std::string raw;std::getline(settings,raw);
        if(raw.size()>=3 && raw.compare(0,3,"\xEF\xBB\xBF")==0)raw.erase(0,3);
        if(!raw.empty()&&raw.back()=='\r')raw.pop_back();
        auto count=MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,raw.c_str(),-1,nullptr,0);
        std::wstring folder(static_cast<size_t>(std::max(1,count)),L'\0');
        if(!count || !MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,raw.c_str(),-1,folder.data(),count))
            throw std::runtime_error("invalid worker directory");
        folder.resize(count-1);
        auto receipt=std::filesystem::path(folder)/L"native-levels.log";
        auto log=[&](const std::string &s){std::ofstream out(receipt,std::ios::app);out<<s<<std::endl;};
        log("source-plan-level entered");
        try {
        ACHAR handle[128]{};
        if(acedGetString(Adesk::kFalse,L"\nDatum handle: ",handle,_countof(handle))!=RTNORM)throw std::runtime_error("handle prompt");
        double target{};
        if(acedGetReal(L"\nElevation in metres: ",&target)!=RTNORM || !std::isfinite(target))throw std::runtime_error("height prompt");
        AcDbObjectId id;
        if(doc->database()->getAcDbObjectId(id,false,AcDbHandle(std::wcstoull(handle,nullptr,16)),0)!=Acad::eOk)
            throw std::runtime_error("invalid datum handle");
        auto old=std::stod(label(id));log("source label "+std::to_string(old)+" target "+std::to_string(target));
        const auto delta=target-old;
        if(std::abs(delta)<0.000001)return;
        AcDbVoidPtrArray parts;
        Acad::ErrorStatus er=Acad::eNullEntityPointer;
        {
            AcDbObjectPointer<AcDbEntity> e(id,AcDb::kForRead);
            if(e.openStatus()!=Acad::eOk)throw std::runtime_error("read datum");
            er=e->explode(parts);
        }
        AcGePoint3d pick;double length=0.;
        for(int i=0;i<parts.length();++i){
            auto *part=static_cast<AcDbEntity*>(parts[i]);
            if(auto *line=AcDbLine::cast(part)){
                auto d=line->startPoint().distanceTo(line->endPoint());
                if(d>length){length=d;pick=line->startPoint()+(line->endPoint()-line->startPoint())*.5;}
            }
            delete part;
        }
        if(er!=Acad::eOk || length<=0)throw std::runtime_error("datum picking line");
        AcDbViewTableRecord view;
        view.setTarget(AcGePoint3d::kOrigin);view.setViewDirection(AcGeVector3d::kZAxis);view.setViewTwist(0);
        view.setCenterPoint({pick.x,pick.y});view.setWidth(6000);view.setHeight(6000);
        if(acedSetCurrentView(&view,nullptr)!=Acad::eOk)throw std::runtime_error("model view");
        resbuf wcs{},ucs{},savedSnap{},off{};wcs.restype=ucs.restype=RTSHORT;wcs.resval.rint=0;ucs.resval.rint=1;
        ads_point in{pick.x,pick.y,pick.z},pt{};
        if(acedTrans(in,&wcs,&ucs,0,pt)!=RTNORM)throw std::runtime_error("coordinate system");
        acedGetVar(L"OSMODE",&savedSnap);off.restype=RTSHORT;off.resval.rint=0;acedSetVar(L"OSMODE",&off);
        struct RestoreSnap {resbuf &value;~RestoreSnap(){acedSetVar(L"OSMODE",&value);}} restoreSnap{savedSnap};
        auto manager=doc->inputPointManager();
        auto invoke=[&](LevelEditor &editor,int method){
            bool apply=method!=0;
            if(manager->addInputContextReactor(&editor)!=Acad::eOk)throw std::runtime_error("input events");
            int rc{};
            try{
                if(method==0)rc=acedCommandS(RTSTR,L"TChangeValElev",RTSTR,L"",RTNONE);
                else if(method==1)rc=acedCommandS(RTSTR,L"TChangeValElev",RT3DPOINT,pt,RTSTR,L"",RTSTR,L"",RTNONE);
                else{ads_name en{};if(acdbGetAdsName(en,id)!=Acad::eOk)throw std::runtime_error("entity name");
                    rc=acedCommandS(RTSTR,L"TChangeValElev",RTENAME,en,RTSTR,L"",RTSTR,L"",RTNONE);}
            }catch(...){manager->removeInputContextReactor(&editor);throw;}
            manager->removeInputContextReactor(&editor);
            log(std::string(apply?"apply ":"setup ")+"rc="+std::to_string(rc)+" observed="+std::to_string(editor.observed)+" selected="+std::to_string(editor.selected.size()));
            if(!editor.observed || (apply && (!editor.selected.empty() && (editor.selected.size()!=1 || editor.selected[0]!=id))))
                throw std::runtime_error("elevation editor or selected entity");
        };
        wchar_t buf[60]{};
        swprintf_s(buf,L"%.3f",std::abs(delta));
        LevelEditor setup;setup.amount=buf;setup.positive=delta>0;setup.setting=true;
        auto restore=[&](){if(setup.changed){LevelEditor reset;reset.amount=setup.original;reset.positive=setup.priorPositive;reset.setting=true;invoke(reset,false);}};
        try{
            invoke(setup,0);
            for(int method:{1,2}){
                LevelEditor apply;apply.amount=buf;apply.positive=delta>0;invoke(apply,method);
                if(std::abs(std::stod(label(id))-target)<.0001)break;
            }
        }catch(...){restore();throw;}
        restore();
        if(std::abs(std::stod(label(id))-target)>.0001)throw std::runtime_error("reopened elevation text");
        }catch(const std::exception &problem){log(problem.what());throw;}
    }catch(const std::exception& error){acutPrintf(L"\nSource plan elevation: %hs",error.what());}
}
}
extern "C" AcRx::AppRetCode acrxEntryPoint(AcRx::AppMsgCode msg,void* module){
    switch(msg){
    case AcRx::kInitAppMsg:
        acrxDynamicLinker->unlockApplication(module);acrxDynamicLinker->registerAppMDIAware(module);
        acedRegCmds->addCommand(L"SOURCE_PLAN_LEVEL",L"SOURCEPLANDIMREAD",L"SOURCEPLANDIMREAD",ACRX_CMD_MODAL,readDimension);
        acedRegCmds->addCommand(L"SOURCE_PLAN_LEVEL",L"SOURCEPLANLEVEL",L"SOURCEPLANLEVEL",ACRX_CMD_MODAL,editLevel);
        break;
    case AcRx::kUnloadAppMsg: acedRegCmds->removeGroup(L"SOURCE_PLAN_LEVEL");break;
    default:break;
    }
    return AcRx::kRetOK;
}

