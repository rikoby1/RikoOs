#version 450
layout(location=0) out vec4 color;
layout(set=0, binding=0) uniform sampler2D referenceTexture;
void main() {
    ivec2 tile = ivec2(gl_FragCoord.xy) / 8;
    color = texture(referenceTexture, (vec2(tile % 2) + 0.5) / 2.0);
}
