Texture2D<float4> referenceTextures[2] : register(t2, space0);
SamplerState referenceSampler : register(s0, space1);
cbuffer Geometry : register(b0, space2) {
    float4 points[3];
    float4 tint;
}

float4 pixel(float4 position : SV_Position) : SV_Target0 {
    int2 tile = int2(position.xy) / 8;
    return referenceTextures[1].Sample(referenceSampler, (float2(tile % 2) + 0.5) / 2.0) * tint;
}
