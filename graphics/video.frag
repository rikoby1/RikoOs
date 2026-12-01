#version 450
layout(location=0) out vec4 color;
layout(set=0, binding=2) uniform texture2D frames[2];
layout(set=1, binding=0) uniform sampler frameSampler;

uint overlayPeriod();

void main() {
    ivec2 pixel = ivec2(gl_FragCoord.xy);
    ivec2 lumaSize = textureSize(sampler2D(frames[1], frameSampler), 0);
    ivec2 chromaSize = textureSize(sampler2D(frames[0], frameSampler), 0);
    float luma = texelFetch(sampler2D(frames[1], frameSampler), pixel, 0).r;
    vec2 chroma = texelFetch(sampler2D(frames[0], frameSampler), pixel / (lumaSize / chromaSize), 0).rg;
    vec3 sampleYuv = vec3(luma, chroma);
    ivec3 yuv = ivec3(round(sampleYuv * 255.0)) - ivec3(16, 128, 128);
    int y = 298 * yuv.x;
    ivec3 rgb = (ivec3(y + 409 * yuv.z,
                      y - 100 * yuv.y - 208 * yuv.z,
                      y + 516 * yuv.y) + 128) >> 8;
    color = vec4(vec3(clamp(rgb, ivec3(0), ivec3(255))) / 255.0, 1.0);
    if (pixel.y < 8 && uint(pixel.x / 16) % max(overlayPeriod(), 1u) == 0u)
        color = vec4(1);
}
