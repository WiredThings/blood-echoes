// SPDX-License-Identifier: GPL-2.0-or-later
// Real Metal function creation/readback through the original v1/v2/v3 consumers.
#include "video_core/renderer_metal/mtl_local_library.h"
#include <cassert>
#include <fstream>
#include <iostream>
#include <iterator>
int main(int argc,char** argv){@autoreleasepool{
    if(argc==5&&std::string_view(argv[1])=="--scan") {
        const std::filesystem::path folder=argv[2];const auto cohort=argv[3],build=argv[4];
        size_t count=0,bytes=0;
        for(const auto& entry:std::filesystem::directory_iterator(folder/"artifacts"/build)) {
            const auto name=entry.path().filename().string();
            if(!name.ends_with(".metallib"))continue;
            @autoreleasepool {
                auto pair=Metal::LibraryContainer::Lookup(folder,cohort,build,name.substr(0,64));assert(pair);
                auto receipt=[NSJSONSerialization JSONObjectWithData:pair.receipt options:0 error:nil];
                assert(Metal::LocalAot::Integer(receipt,@"library_bytes",pair.library.length));
                assert(Metal::LocalAot::String(receipt,@"library_sha256",Metal::LocalAot::Sha(pair.library.bytes,pair.library.length)));
                ++count;bytes+=pair.library.length;
            }
        }
        auto& s=Metal::LibraryContainer::State();assert(count>0&&s.index_loads==1&&s.pack_opens==1);
        std::cout<<"PASS real scan libraries="<<count<<" library_bytes="<<bytes<<" index_loads="<<s.index_loads
                 <<" pack_opens="<<s.pack_opens<<" range_reads="<<s.range_reads<<'\n';return 0;
    }
    assert(argc==5);
    auto native=MTLCreateSystemDefaultDevice();assert(native);
    std::ifstream input(argv[1]);const std::string source((std::istreambuf_iterator<char>(input)),{});
    const int schema=std::atoi(argv[2]);const bool expected=std::atoi(argv[3]);
    id<MTLLibrary> library=nil;id<MTLFunction> function=nil;
    if(schema==2) {
        auto options=[MTLCompileOptions new];options.languageVersion=MTLLanguageVersion3_1;
        options.mathMode=MTLMathModeSafe;options.mathFloatingPointFunctions=MTLMathFloatingPointFunctionsFast;
        Metal::LocalLibrary::Origin origin;
        library=Metal::LocalLibrary::Build(native,@(source.c_str()),options,nullptr,
            [&](id<MTLLibrary> l){function=[l newFunctionWithName:@"main0"];return bool(function);},true,&origin);
        assert((origin.route==Metal::LocalLibrary::Route::LocalMetallib)==expected);
    }else {
        auto result=Metal::LocalAot::Try(native,source,"main0",false,false,true,nil,schema==3);
        assert(bool(result.library)==expected);library=result.library;function=result.function;
    }
    if(expected) {
        assert(library&&function);
        auto pipeline=[native newComputePipelineStateWithFunction:function error:nil];assert(pipeline);
        auto output=[native newBufferWithLength:64*sizeof(uint32_t) options:MTLResourceStorageModeShared];
        auto command=[[native newCommandQueue] commandBuffer];auto encoder=[command computeCommandEncoder];
        [encoder setComputePipelineState:pipeline];[encoder setBuffer:output offset:0 atIndex:0];
        [encoder dispatchThreads:MTLSizeMake(64,1,1) threadsPerThreadgroup:MTLSizeMake(16,1,1)];
        [encoder endEncoding];[command commit];[command waitUntilCompleted];
        assert(command.status==MTLCommandBufferStatusCompleted);
        for(uint32_t i=0;i<64;++i)assert(((uint32_t*)output.contents)[i]==((i*17u)^0x12345678u));
    }
    // Repeat direct reads in this process to verify retained index/pack handles.
    const auto folder=std::filesystem::path(std::getenv("BB_MTL_LOCAL_AOT_ROOT"))/std::getenv("BB_MTL_LOCAL_AOT_COHORT");
    const auto key=argv[4];auto& state=Metal::LibraryContainer::State();
    const auto before=state.pack_opens;
    for(int i=0;i<8;++i)Metal::LibraryContainer::Lookup(folder,std::getenv("BB_MTL_LOCAL_AOT_COHORT"),std::getenv("BB_MTL_LOCAL_AOT_BUILD_ID"),key);
    std::cout<<"PASS schema="<<schema<<" local="<<expected<<" pack_opens="<<state.pack_opens
             <<" repeated_opens="<<(state.pack_opens-before)<<" ranges="<<state.range_reads<<'\n';
}}
