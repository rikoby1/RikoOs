#version 450
layout(location=0) out vec4 color;
layout(set=0, binding=2) uniform texture2D referenceTextures[2];
layout(set=1, binding=0) uniform sampler referenceSampler;
layout(set=2, binding=0, std140) uniform Geometry { vec4 points[3]; vec4 tint; } geometry;
void main() {
    ivec2 tile = ivec2(gl_FragCoord.xy) / 8;
    color = texture(sampler2D(referenceTextures[1], referenceSampler), (vec2(tile % 2) + 0.5) / 2.0) * geometry.tint;
}
