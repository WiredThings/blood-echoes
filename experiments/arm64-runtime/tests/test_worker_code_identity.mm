// SPDX-License-Identifier: GPL-2.0-or-later
// Include the implementation in this AUTHOR-ONLY translation unit to exercise
// its private observations; no test factory/hook is exposed by production code.
#include "../src/bundled_runtime_admission.mm"
#define main CompleteAdmissionAuthorMain
#define Image FixtureMachO
#include "test_bundled_runtime_admission.mm"
#undef Image
#undef main

int main(int argc,char**argv){@autoreleasepool{
 assert(argc==2);const auto base=fs::canonical(argv[1]);assert(fs::is_empty(base));unsigned n=1000;
 auto observe=[](Fixture&f,BbBundledRuntime::Ledger&ledger){return BbBundledRuntime::TryAdmitObserved(f.code/"bin/game-module-preparer",{},&ledger);};
 auto loaded=[](const Admission&a){std::vector<fs::path>paths;for(const auto&[name,path]:a.runtime)paths.push_back(path);paths.push_back("/usr/lib/libSystem.B.dylib");paths.push_back("/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation");return paths;};
 auto digest=[&](const std::optional<Admission>&a,const BbBundledRuntime::Ledger&l,const fs::path&path){return BbBundledRuntime::ObservedWorkerDigest(a,l,path,path,loaded(*a));};
 {BbBundledRuntime::Ledger empty;assert(!BbBundledRuntime::ObservedWorkerDigest(std::nullopt,empty,{},{},{}));assert(!AdmittedWorkerLibrarySHA256("/not-a-code-file"));++passed;}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto cpu=BbBundledRuntime::TryAdmitObserved(f.code/"bin/bb-probe-metal",{},&ledger);assert(!BbBundledRuntime::ObservedWorkerDigest(cpu,ledger,{},{},{}));++passed;}
 {Fixture f(base,++n);auto a=f.Admit("bin/game-module-preparer");BbBundledRuntime::Ledger not_observed;Refused([&]{digest(a,not_observed,f.code/"bin/gpu-metal-arm64/libbbgpu.dylib");});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");auto before=ledger.total;auto files=ledger.files.size();auto got=digest(a,ledger,path);assert(got&&BbBundledRuntime::Hex(*got)==Hash(path));++passed;assert(digest(a,ledger,path)==got&&ledger.total==before&&ledger.files.size()==files);++passed;assert(ledger.files.size()==6);++passed;}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);Refused([&]{digest(a,ledger,a->executable);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");Refused([&]{BbBundledRuntime::ObservedWorkerDigest(a,ledger,path,a->executable,loaded(*a));});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");a->runtime_sha256["bin/gpu-metal-arm64/libbbgpu.dylib"]=std::string(64,'a');Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");auto paths=loaded(*a);paths.push_back(f.code/"bin/gpu-metal/libbbgpu.dylib");Refused([&]{BbBundledRuntime::ObservedWorkerDigest(a,ledger,path,path,paths);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");Refused([&]{BbBundledRuntime::ObservedWorkerDigest(a,ledger,path,path,{a->executable});});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");auto alias=f.root/"image-alias";fs::create_symlink(path,alias);auto paths=loaded(*a);paths.push_back(alias);Refused([&]{BbBundledRuntime::ObservedWorkerDigest(a,ledger,path,path,paths);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");Put(path,"changed loaded backend");Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");auto bytes=FixtureMachO(MH_DYLIB);auto replacement=f.root/"replacement";Put(replacement,bytes);fs::rename(replacement,path);assert(Hash(path)==a->runtime_sha256.at("bin/gpu-metal-arm64/libbbgpu.dylib"));Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");chmod(path.c_str(),0600);Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");chmod(path.c_str(),0000);Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");fs::create_hard_link(path,f.root/"hard-link");Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");fs::rename(path,f.root/"original-library");fs::create_symlink(f.root/"original-library",path);Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");fs::remove(path);Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);auto path=a->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib");f.local[@"schema"]=@2;f.Seal();Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);f.Fex();auto dep=f.code/"deps-metal-arm64/lib/libAuthored.dylib";Put(dep,FixtureMachO(MH_DYLIB));auto sha=Ns(Hash(dep));f.native[@"frozen_runtime"][@"deps-metal-arm64/lib/libAuthored.dylib"]=sha;f.fexKit[@"runtime_dependencies"][@"deps-metal-arm64/lib/libAuthored.dylib"]=sha;auto path=f.code/"bin/gpu-metal-arm64/libbbgpu.dylib";Put(path,FixtureMachO(MH_DYLIB,"@loader_path/../../deps-metal-arm64/lib/libAuthored.dylib"));f.native[@"frozen_runtime"][@"bin/gpu-metal-arm64/libbbgpu.dylib"]=Ns(Hash(path));f.Seal();BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);assert(digest(a,ledger,path));++passed;Put(dep,"dependency changed after admission");Refused([&]{digest(a,ledger,path);});}
 {Fixture f(base,++n);f.Fex();for(const auto&name:{"deps-metal-arm64/lib/libOrder.dylib","fex-disk-deps/lib/libOrder.dylib"}){Put(f.code/name,FixtureMachO(MH_DYLIB));auto sha=Ns(Hash(f.code/name));f.native[@"frozen_runtime"][Ns(name)]=sha;f.fexKit[@"runtime_dependencies"][Ns(name)]=sha;}
  auto path=f.code/"bin/gpu-metal-arm64/libbbgpu.dylib";Put(path,FixtureMachO(MH_DYLIB,"@rpath/libOrder.dylib",{"@loader_path/../../deps-metal-arm64/lib","@loader_path/../../fex-disk-deps/lib"}));f.native[@"frozen_runtime"][@"bin/gpu-metal-arm64/libbbgpu.dylib"]=Ns(Hash(path));f.Seal();BbBundledRuntime::Ledger ledger;auto a=observe(f,ledger);assert(digest(a,ledger,path)&&a->runtime.contains("deps-metal-arm64/lib/libOrder.dylib")&&!a->runtime.contains("fex-disk-deps/lib/libOrder.dylib"));++passed;
  auto paths=loaded(*a);for(auto&image:paths)if(image==f.code/"deps-metal-arm64/lib/libOrder.dylib")image=f.code/"fex-disk-deps/lib/libOrder.dylib";Refused([&]{BbBundledRuntime::ObservedWorkerDigest(a,ledger,path,path,paths);});
 }
 auto static_image=[](Fixture&f,const std::vector<unsigned char>&bytes){
  const auto worker=f.code/"bin/game-module-preparer";
  Put(worker,bytes);chmod(worker.c_str(),0755);
  f.native[@"frozen_runtime"][@"bin/game-module-preparer"]=Ns(Hash(worker));
  f.native[@"module_worker_linkage"]=Ns(StaticModuleLinkage);f.Seal();
 };
 auto observe_static=[](Fixture&f,BbBundledRuntime::Ledger&ledger,
                        std::optional<BbBundledRuntime::StaticModuleRendererProof>&proof){
  return BbBundledRuntime::TryAdmitObserved(f.code/"bin/game-module-preparer",{},&ledger,&proof);
 };
 {Fixture f(base,++n);static_image(f,FixtureMachO(MH_EXECUTE));BbBundledRuntime::Ledger ledger;
  std::optional<BbBundledRuntime::StaticModuleRendererProof> proof;
  auto a=observe_static(f,ledger,proof);
  assert(a&&proof&&a->runtime.size()==1&&a->runtime.contains("bin/game-module-preparer")&&
         proof->renderer==f.code/"bin/gpu-metal-arm64/libbbgpu.dylib"&&!ledger.files.contains(proof->renderer));++passed;
  assert(f.Admit()&&f.Admit("bin/game-pso-preparer")->runtime.contains("bin/gpu-metal-arm64/libbbgpu.dylib"));++passed;
  auto producer=BbBundledRuntime::AdmitStaticModuleRenderer(*proof);
  const auto bytes=producer.total;
  auto observe_capture=[&](const fs::path&backend,const fs::path&compiler,const std::vector<fs::path>&images){
   return BbBundledRuntime::ObservedStaticModuleRendererDigest(*a,ledger,*proof,producer,backend,compiler,images);
  };
  const auto got=observe_capture(proof->renderer,a->executable,loaded(*a));
  assert(BbBundledRuntime::Hex(got)==Hash(proof->renderer)&&producer.total==bytes);++passed;
  Refused([&]{observe_capture(a->executable,a->executable,loaded(*a));});
  Refused([&]{observe_capture(proof->renderer,proof->renderer,loaded(*a));});
  auto extra=loaded(*a);extra.push_back(proof->renderer);
  Refused([&]{observe_capture(proof->renderer,a->executable,extra);});
  Refused([&]{observe_capture(proof->renderer,a->executable,{"/usr/lib/libSystem.B.dylib"});});
  auto replacement=f.root/"producer-same-bytes";Put(replacement,FixtureMachO(MH_DYLIB));
  fs::rename(replacement,proof->renderer);
  assert(Hash(proof->renderer)==proof->sha256);
  Refused([&]{observe_capture(proof->renderer,a->executable,loaded(*a));});
 }
 {Fixture f(base,++n);static_image(f,FixtureMachO(MH_EXECUTE));BbBundledRuntime::Ledger ledger;
  std::optional<BbBundledRuntime::StaticModuleRendererProof> proof;
  auto a=observe_static(f,ledger,proof);assert(a&&proof);
  Put(proof->renderer,"bad capture renderer");
  Refused([&]{BbBundledRuntime::AdmitStaticModuleRenderer(*proof);});
 }
 {Fixture f(base,++n);static_image(f,FixtureMachO(MH_EXECUTE));
  [f.native removeObjectForKey:@"module_worker_linkage"];f.Seal();
  Refused([&]{f.Admit("bin/game-module-preparer");});
 }
 {Fixture f(base,++n);f.native[@"module_worker_linkage"]=@"unknown-module-worker";
  f.Seal();Refused([&]{f.Admit();});Refused([&]{f.Admit("bin/game-module-preparer");});
 }
 {Fixture f(base,++n);f.native[@"module_worker_linkage"]=Ns(StaticModuleLinkage);f.Seal();
  Refused([&]{f.Admit();});Refused([&]{f.Admit("bin/game-module-preparer");});
 }
 {Fixture f(base,++n);f.Fex();
  const auto support=f.code/"deps-metal-arm64/lib/libModuleSupport.dylib";
  const auto renderer=f.code/"bin/gpu-metal-arm64/libbbgpu.dylib";
  Put(support,FixtureMachO(MH_DYLIB,"@loader_path/"+renderer.lexically_relative(support.parent_path()).string()));
  auto sha=Ns(Hash(support));f.native[@"frozen_runtime"][@"deps-metal-arm64/lib/libModuleSupport.dylib"]=sha;
  f.fexKit[@"runtime_dependencies"][@"deps-metal-arm64/lib/libModuleSupport.dylib"]=sha;
  static_image(f,FixtureMachO(MH_EXECUTE,"@loader_path/"+support.lexically_relative(f.code/"bin").string()));
  Refused([&]{f.Admit("bin/game-module-preparer");});
 }
 {Fixture f(base,++n);auto bytes=FixtureMachO(MH_EXECUTE,{},{"@loader_path"});
  const uint32_t command=LC_DYLD_ENVIRONMENT;std::memcpy(bytes.data()+sizeof(mach_header_64),&command,sizeof(command));
  static_image(f,bytes);Refused([&]{f.Admit("bin/game-module-preparer");});
 }
 auto pso_image=[](Fixture&f,const std::vector<unsigned char>&bytes){
  const auto worker=f.code/"bin/game-pso-preparer";
  Put(worker,bytes);chmod(worker.c_str(),0755);
  f.native[@"frozen_runtime"][@"bin/game-pso-preparer"]=Ns(Hash(worker));
  f.native[@"pso_worker_linkage"]=Ns(StaticPsoLinkage);f.Seal();
 };
 auto pso_observe=[](Fixture&f,BbBundledRuntime::Ledger&ledger,bool&detached){
  return BbBundledRuntime::TryAdmitObserved(f.code/"bin/game-pso-preparer",{},&ledger,nullptr,&detached);
 };
 {Fixture f(base,++n);BbBundledRuntime::Ledger ledger;bool detached=true;auto a=pso_observe(f,ledger,detached);
  assert(a&&!detached&&a->runtime.contains("bin/gpu-metal-arm64/libbbgpu.dylib")&&f.Admit());
  BbBundledRuntime::WorkerLoadedImages(*a,loaded(*a));++passed;
 }
 {Fixture f(base,++n);pso_image(f,FixtureMachO(MH_EXECUTE));BbBundledRuntime::Ledger ledger;
  bool detached=false;auto a=pso_observe(f,ledger,detached);
  const auto renderer=f.code/"bin/gpu-metal-arm64/libbbgpu.dylib";
  assert(a&&detached&&a->runtime.size()==1&&a->runtime.contains("bin/game-pso-preparer")&&
         !ledger.files.contains(renderer));++passed;
  assert(f.Admit()->Runtime("bin/gpu-metal-arm64/libbbgpu.dylib")==renderer&&
         f.Admit("bin/game-module-preparer")->runtime.contains("bin/gpu-metal-arm64/libbbgpu.dylib"));++passed;
  auto images=loaded(*a);BbBundledRuntime::WorkerLoadedImages(*a,images,true);++passed;
  // Model a renderer introduced after the initially accepted dyld snapshot.
  images.push_back(renderer);Refused([&]{BbBundledRuntime::WorkerLoadedImages(*a,images,true);});
  Refused([&]{BbBundledRuntime::WorkerLoadedImages(*a,{"/usr/lib/libSystem.B.dylib"},true);});
 }
 {Fixture f(base,++n);f.native[@"pso_worker_linkage"]=Ns(StaticPsoLinkage);f.Seal();
  Refused([&]{f.Admit();});Refused([&]{f.Admit("bin/game-pso-preparer");});
 }
 {Fixture f(base,++n);pso_image(f,FixtureMachO(MH_EXECUTE));
  [f.native removeObjectForKey:@"pso_worker_linkage"];f.Seal();
  Refused([&]{f.Admit();});Refused([&]{f.Admit("bin/game-pso-preparer");});
 }
 {Fixture f(base,++n);for(id invalid in @[@"unknown", @YES, [NSNull null]]){
  f.native[@"pso_worker_linkage"]=invalid;f.Seal();
  Refused([&]{f.Admit();});Refused([&]{f.Admit("bin/game-pso-preparer");});
 }}
 {Fixture f(base,++n);f.Fex();
  const auto support=f.code/"deps-metal-arm64/lib/libPsoSupport.dylib";
  const auto renderer=f.code/"bin/gpu-metal-arm64/libbbgpu.dylib";
  auto support_edge=[&](const std::string&edge){
   Put(support,FixtureMachO(MH_DYLIB,edge));
   const auto name=Ns(support.lexically_relative(f.code).string());const auto sha=Ns(Hash(support));
   f.native[@"frozen_runtime"][name]=sha;f.fexKit[@"runtime_dependencies"][name]=sha;f.Seal();
  };
  support_edge({});
  pso_image(f,FixtureMachO(MH_EXECUTE,"@loader_path/"+support.lexically_relative(f.code/"bin").string()));
  BbBundledRuntime::Ledger ledger;bool detached=false;auto a=pso_observe(f,ledger,detached);
  assert(a&&detached&&a->runtime.size()==2&&f.Admit());++passed;
  BbBundledRuntime::WorkerLoadedImages(*a,loaded(*a),true);++passed;
  support_edge("@loader_path/"+renderer.lexically_relative(support.parent_path()).string());
  Refused([&]{f.Admit();});Refused([&]{f.Admit("bin/game-pso-preparer");});
 }
 {Fixture f(base,++n);auto bytes=FixtureMachO(MH_EXECUTE,{},{"@loader_path"});
  const uint32_t command=LC_DYLD_ENVIRONMENT;std::memcpy(bytes.data()+sizeof(mach_header_64),&command,sizeof(command));
  pso_image(f,bytes);Refused([&]{f.Admit();});Refused([&]{f.Admit("bin/game-pso-preparer");});
 }
 printf("WORKER_CODE_IDENTITY_AUTHOR %u passed; private synthetic observations, no actual formal/dyld/game acceptance\n",passed);return 0;
}}
