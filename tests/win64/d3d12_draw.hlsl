#define RikoRoot "RootConstants(num32BitConstants=16, b0)"
#ifdef __spirv__
struct SceneData { float4 values[4]; };
[[vk::push_constant]] ConstantBuffer<SceneData> scene;
#define values scene.values
#else
cbuffer Scene : register(b0) { float4 values[4]; };
#endif
float4 vertex(uint index : SV_VertexID) : SV_Position { return values[index]; }
#ifdef RIKO_SAMPLE_DRAW
#define SampleRoot "RootConstants(num32BitConstants=16,b0),DescriptorTable(SRV(t0),visibility=SHADER_VISIBILITY_PIXEL),DescriptorTable(Sampler(s0),visibility=SHADER_VISIBILITY_PIXEL)"
Texture2D<float4> image : register(t0);
SamplerState pointSampler : register(s0);
float4 pixel() : SV_Target0 { return values[3] * image.SampleLevel(pointSampler, float2(.75, .5), 0); }
#else
float4 pixel() : SV_Target0 { return values[3]; }
#endif
