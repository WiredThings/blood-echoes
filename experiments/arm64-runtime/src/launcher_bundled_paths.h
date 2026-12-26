// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "session_state.h"
#include <string_view>
namespace BbLauncherPaths {
namespace fs=std::filesystem;
// The code admission is separate. These checks only bind the original selected
// argv/env roles; they do not grant a whole HOME or examine save file contents.
inline bool Nonce(const std::string_view value){return value.size()==32&&value.find_first_not_of("0123456789abcdef")==std::string_view::npos;}
inline bool RestartMatches(const fs::path&user,const std::string_view expected,const char*actual_user,const char*actual_nonce){
 return actual_user&&actual_nonce&&Nonce(expected)&&Nonce(actual_nonce)&&fs::path(actual_user)==user&&expected==actual_nonce;
}
inline fs::path Role(const fs::path& p,bool directory,bool writable){
 BbSession::check(p.is_absolute()&&p==p.lexically_normal()&&p.string().find_first_of("\r\n")==std::string::npos&&p.string().find('\0')==std::string::npos&&fs::canonical(p)==p,"launcher role must be exact canonical path");
 struct stat st{};BbSession::check(!lstat(p.c_str(),&st)&&!S_ISLNK(st.st_mode)&&(directory?S_ISDIR(st.st_mode):S_ISREG(st.st_mode))&&
  st.st_uid==getuid()&&(directory||st.st_nlink==1)&&(!writable||!(st.st_mode&0022)),"launcher role ownership/type/link/mode mismatch");return p;
}
inline void Progress(const fs::path&user){
 // The original runtime_file_configure creates one missing leaf. Do not create
 // or require a QA marker here; preserve its fresh-install behavior.
 const auto type=fs::symlink_status(user).type();
 if(type!=fs::file_type::not_found){Role(user,true,true);return;}
 BbSession::check(user.is_absolute()&&user==user.lexically_normal()&&user.filename()!="."&&user.filename()!=".."&&!user.filename().empty(),"invalid new progress role");
 Role(user.parent_path(),true,true);
}
inline void OriginalApp0(const fs::path&data,const fs::path&base_game,const fs::path&app0){
 if(app0==base_game)return;
 const auto name=app0.filename().string();const bool overlay=name.starts_with("mod-game-")&&name.size()>9;
 if(overlay&&app0.parent_path()==data/"out")return;
 const auto root=data/"arm64-runtime-work/mod-views-v1",generation=app0.parent_path();const auto id=generation.filename().string();
 BbSession::check(overlay&&generation.parent_path()==root/"generations"&&id.size()>65&&id[64]=='-'&&
  std::string_view(id).substr(0,64).find_first_not_of("0123456789abcdef")==std::string_view::npos,
  "launcher app0 is neither selected game nor original merged-mod view");
 // Exact producer namespace and sealed role only. Original source/native
 // readers still own all content, code, ABI and mutation validation.
 Role(data/"arm64-runtime-work",true,true);
 for(const auto&p:{root,root/"generations",generation}){
  Role(p,true,true);struct stat st{};BbSession::check(!lstat(p.c_str(),&st)&&!(st.st_mode&0077),"private persistent Mod view role required");
 }
 struct stat st{};BbSession::check(!lstat(app0.c_str(),&st)&&(st.st_mode&07777)==0500,"sealed persistent Mod view required");
}
inline void Inputs(const fs::path&data,const fs::path&config,const fs::path&boot,const fs::path&content,
 const fs::path&patches,const fs::path&user,const fs::path&base_game,const fs::path&app0){
 Role(data,true,true);Role(data/"out",true,true);
 BbSession::check(config==data/"bbport.ini"&&boot==data/"out/boot-linked.bin"&&content==data/"out/content.bin"&&patches==data/"out/patches.bin","launcher generated input roles disagree with selected data");
 for(const auto&p:{config,boot,content,patches})Role(p,false,true);
 Progress(user);Role(base_game,true,false);Role(app0,true,false);
 OriginalApp0(data,base_game,app0);
}
}
