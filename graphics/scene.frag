#version 450
layout(location=0) out vec4 color;
layout(set=0, binding=3) uniform texture2D referenceTexture;
layout(set=0, binding=7) uniform sampler referenceSampler;
void main() {
    ivec2 tile = ivec2(gl_FragCoord.xy) / 8;
    color = texture(sampler2D(referenceTexture, referenceSampler), (vec2(tile % 2) + 0.5) / 2.0);
}
