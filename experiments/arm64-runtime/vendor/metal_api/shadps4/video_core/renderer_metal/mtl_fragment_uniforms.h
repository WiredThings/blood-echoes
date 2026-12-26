// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <algorithm>
#include <cstdint>
#include <regex>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace Metal {
struct FragmentUniformRewrite { std::string source; unsigned buffers = 0; };

namespace FragmentUniformDetail {
// Every regex below starts with this exact nonempty literal. Locate candidate
// starts with string::find, then run the SAME regex continuously at that point.
// Preserve the preceding character for \b and non-overlapping iterator rules;
// no grammar, locale, bounds or unsafe-resource decision is approximated.
template<class Visit>
inline void Matches(const std::string& text, std::string_view literal,
                    const std::regex& expression, Visit&& visit) {
    for (size_t at=0; (at=text.find(literal,at))!=std::string::npos;) {
        std::match_results<std::string::const_iterator> match;
        auto flags=std::regex_constants::match_continuous;
        if(at) flags|=std::regex_constants::match_prev_avail;
        if(std::regex_search(text.cbegin()+at,text.cend(),match,expression,flags)) {
            if(!visit(match,at)) return;
            at+=size_t(match.length());
        } else ++at;
    }
}
} // namespace FragmentUniformDetail

/// Conservative address-space specialization of generated, read-only material parameters.
/// Every access must have a statically bounded index (literal + optional uniform 8-bit offset),
/// fit within 4 KiB, and use the original uint data[1] layout. No copies or new allocations.
/// Sampling, arithmetic, resources, buffer slots and original canonical cache text are unchanged.
inline FragmentUniformRewrite RewriteFragmentUniforms(const std::string& msl) {
    FragmentUniformRewrite out{msl};
    const auto fragment = msl.find("fragment ");
    if (fragment == std::string::npos) return out;
    const auto body = msl.find("\n{", fragment);
    if (body == std::string::npos) return out;
    // Pointer helpers/atomics or writable resources need original device semantics.
    for (const auto* token : {"atomic", "reinterpret_cast", "const_cast", "access::write", "access::read_write", "memory_barrier", "spvPhysicalPointer"})
        if (msl.find(token) != std::string::npos) return out;
    const std::string head=msl.substr(fragment,body-fragment), code=msl.substr(body);
    for(size_t p=0;(p=head.find("device ",p))!=std::string::npos;++p)
        if(p<6 || head.substr(p-6,6)!="const ") return out;
    static const std::regex arg(R"(const device ([_A-Za-z][_A-Za-z0-9]*)& (ssbo_[0-9]+) \[\[buffer\(([0-9]+)\)\]\])");
    static const std::regex off(R"(uint (buf[0-9]+_(?:dword_)?off) = extract_bits\(push_data\.buf_offsets[0-9]+\.[xyzw], [0-9]+u, 8u\)( >> 2u)?;)");
    static const std::regex shifted(R"(uint (buf[0-9]+_dword_off) = (buf[0-9]+_off) >> 2u;)");
    std::unordered_map<std::string, unsigned> offsets;
    FragmentUniformDetail::Matches(code,"uint buf",off,[&](const auto& match,size_t) {
        offsets[match[1]]=match[2].matched?63:255;return true;
    });
    FragmentUniformDetail::Matches(code,"uint buf",shifted,[&](const auto& match,size_t) {
        if(offsets.contains(match[2])) offsets[match[1]]=offsets[match[2]]>>2;return true;
    });
    // Uniform offset variables are immutable generated locals, never a varying or reassigned.
    for(auto i=offsets.begin();i!=offsets.end();) {
        const std::regex assign("\\b"+i->first+R"(\s*(?:=(?!=)|\+=|-=|\*=|/=|\+\+|--))");
        unsigned assignments=0;
        FragmentUniformDetail::Matches(code,i->first,assign,[&](const auto&,size_t) {
            return ++assignments<2;
        });
        if(assignments!=1) i=offsets.erase(i);else ++i;
    }
    struct Edit {size_t at;};std::vector<Edit> edits;
    FragmentUniformDetail::Matches(head,"const device ",arg,[&](const auto& argument,size_t position) {
        const std::string type=argument[1], name=argument[2];
        const std::regex layout("struct "+type+R"(\s*\{\s*uint data\[1\];\s*\};)");
        bool has_layout=false;
        FragmentUniformDetail::Matches(msl,"struct "+type,layout,[&](const auto&,size_t) {
            has_layout=true;return false;
        });
        if(!has_layout) return true;
        const std::regex use("\\b"+name+R"(\b)");
        const std::regex access("^"+name+R"(\.data\[(?:([0-9]+)u)(?: \+ (buf[0-9]+_(?:dword_)?off))?\])");
        bool valid=true;unsigned accesses=0;
        FragmentUniformDetail::Matches(code,name,use,[&](const auto&,size_t use_position) {
            // Match the same anchored expression directly against the original suffix.
            // Avoid a full suffix allocation/copy for every read; no match flags change.
            std::match_results<std::string::const_iterator> match;
            if(!std::regex_search(code.cbegin()+use_position,code.cend(),match,access)) {valid=false;return false;}
            std::uint64_t upper=0;
            try {upper=std::stoull(match[1]);}catch(...) {valid=false;return false;}
            if(upper>=1024) {valid=false;return false;}
            if(match[2].matched) {const auto v=offsets.find(match[2]);if(v==offsets.end()) {valid=false;return false;} upper+=v->second;}
            if(upper>=1024) {valid=false;return false;}
            ++accesses;return true;
        });
        if(valid && accesses) edits.push_back({fragment+position});
        return true;
    });
    for(auto i=edits.rbegin();i!=edits.rend();++i) out.source.replace(i->at,12,"constant");
    out.buffers=unsigned(edits.size());return out;
}
} // namespace Metal
