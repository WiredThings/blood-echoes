// SPDX-License-Identifier: GPL-2.0-or-later

#include "common/serdes.h"
#include "video_core/renderer_metal/mtl_pipeline_cache.h"

namespace Metal {

void GraphicsSerialization::Serialize(Serialization::Archive& ar) const {
    Serialization::Writer writer{ar};
    writer.Write(static_cast<u32>(vertex_attributes.size()));
    for (const VertexAttribute& attribute : vertex_attributes) {
        writer.Write(attribute.location);
        writer.Write(static_cast<u32>(attribute.per_instance));
        writer.Write(attribute.divisor);
    }
}

bool GraphicsSerialization::Deserialize(Serialization::Archive& ar) {
    Serialization::Reader reader{ar};
    u32 count{};
    reader.Read(count);
    if (count > VideoCore::MaxVertexBufferCount) {
        throw Serialization::CorruptData{"too many vertex attributes in the pipeline cache"};
    }
    vertex_attributes.resize(count);
    for (VertexAttribute& attribute : vertex_attributes) {
        u32 per_instance{};
        reader.Read(attribute.location);
        reader.Read(per_instance);
        reader.Read(attribute.divisor);
        attribute.per_instance = per_instance != 0;
    }
    return true;
}

} // namespace Metal
