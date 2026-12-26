// SPDX-License-Identifier: GPL-2.0-or-later
// Differential original regex grammar, including word-boundary/candidate gaps.
#include <cassert>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <sstream>
#include <vector>
#include "mtl_fragment_uniforms.h"
#include "reference.h"
static std::string Source() {
 return "struct U { uint data[1]; };\nfragment uint pixel(const device U& ssbo_1 [[buffer(1)]])\n{\n"
        "uint buf0_off = extract_bits(push_data.buf_offsets0.x, 0u, 8u);\n"
        "uint buf0_dword_off = buf0_off >> 2u;\n"
        "uint value = ssbo_1.data[0u + buf0_dword_off];\nreturn value;\n}\n";
}
int main(int argc,char**argv) {
 std::vector<std::string> cases{Source(),"fragment x\n{\n}"};
 assert(Metal::RewriteFragmentUniforms(cases.front()).buffers==1);
 for(const std::string assignment:{"buf0_off += 1u;","buf0_off -= 1u;","buf0_off *= 1u;","buf0_off /= 1u;",
   "buf0_off++;","buf0_off--;","xbuf0_off = 2u;","buf0_offx = 2u;","buf0_off == 2u;","buf0_dword_off=1u;",
   "ssbo_1;","xssbo_1;","ssbo_10;","_ssbo_1;","ssbo_1x;","// buf0_off++;","ssbo_1.data[1024u];"}) {
  for(const std::string gap:{""," ","\n","\t","\r\n","\v","\f","\x7f","\xc3\xa9"}) {
   auto s=Source();s.insert(s.find("return value;"),gap+assignment+"\n");cases.push_back(std::move(s));
  }
 }
 std::mt19937 random(0x20261108);
 const std::vector<std::string> changes{"","x","_","0"," ","\n","\t",";","/*","*/","buf0_off","ssbo_1","=","==","++","[","]","\x80"};
 for(unsigned i=0;i<2048;++i) {
  auto s=Source();
  for(unsigned n=0;n<1+i%5;++n) {
   const auto at=random()%(s.size()+1);s.insert(at,changes[random()%changes.size()]);
  }
  cases.push_back(std::move(s));
 }
 std::vector<std::string> paths;
 if(argc==3&&std::string_view(argv[1])=="--file-list") {
  std::ifstream list(argv[2]);assert(list);std::string path;
  while(std::getline(list,path))paths.push_back(path);
 } else for(int i=1;i<argc;++i)paths.emplace_back(argv[i]);
 size_t corpus_files=0;
 for(const auto& path:paths) {
  std::ifstream file(path);assert(file);std::stringstream contents;contents<<file.rdbuf();auto text=contents.str();
  auto at=text.find("// ---- MSL");assert(at!=std::string::npos);at=text.find('\n',at);assert(at!=std::string::npos);
  cases.push_back(text.substr(at+1));++corpus_files;
 }
 size_t eligible=0,bytes=0;
 for(size_t i=0;i<cases.size();++i) {
  const auto before=LiteralReference::RewriteFragmentUniforms(cases[i]);const auto after=Metal::RewriteFragmentUniforms(cases[i]);
  if(before.source!=after.source||before.buffers!=after.buffers){std::cerr<<"DIFFERENTIAL FAILURE case "<<i<<'\n';return 1;}
  eligible+=after.buffers!=0;bytes+=cases[i].size();
 }
 std::cout<<"cases "<<cases.size()<<" corpus_files "<<corpus_files<<" eligible "<<eligible<<" bytes "<<bytes<<'\n';
 // ABBA on the same COMPLETE corpus. Relative algorithm cost only.
 for(bool candidate:{false,true,true,false}) {
  const auto start=std::chrono::steady_clock::now();size_t checksum=0;
  for(const auto& text:cases) {
   if(candidate){auto result=Metal::RewriteFragmentUniforms(text);checksum+=result.source.size()+result.buffers;}
   else{auto result=LiteralReference::RewriteFragmentUniforms(text);checksum+=result.source.size()+result.buffers;}
  }
  std::cout<<(candidate?"candidate ":"reference ")<<std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count()<<" checksum "<<checksum<<'\n';
 }
 std::cout<<"PASS exact original rewrite bytes and counts, literal candidates, boundaries and unsafe fallbacks\n";
}
