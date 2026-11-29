#ifndef RIKO_WAVE64_GLSL
#define RIKO_WAVE64_GLSL

shared uint wave64_values[64];
shared uint wave64_predicates[64];
shared uint wave64_ballot_words[2];

// Every invocation reaches both barriers. No host subgroup-width assumption.
uint wave64_readlane(uint value, uint source_lane) {
    wave64_values[gl_LocalInvocationIndex] = value;
    barrier();
    uint result = wave64_values[source_lane];
    barrier();
    return result;
}

// A 64-invocation compute workgroup represents one guest wave. Every
// invocation must reach this function uniformly, including inactive lanes.
uvec4 wave64_exchange(uint value, bool executing, bool predicate, uint source_lane) {
    uint lane = gl_LocalInvocationIndex;
    wave64_values[lane] = value;
    wave64_predicates[lane] = uint(executing && predicate);
    barrier();

    if ((lane & 31u) == 0u) {
        uint word = 0u;
        for (uint i = 0u; i < 32u; ++i)
            word |= wave64_predicates[lane + i] << i;
        wave64_ballot_words[lane >> 5] = word;
    }
    barrier();

    uint low = wave64_ballot_words[0];
    uint high = wave64_ballot_words[1];
    uint lower_bits = (1u << (lane & 31u)) - 1u;
    uint prefix = lane < 32u ? uint(bitCount(low & lower_bits))
                            : uint(bitCount(low) + bitCount(high & lower_bits));
    uint read_value = wave64_values[source_lane & 63u];
    // All reads must complete before a later translated operation reuses scratch.
    barrier();
    return uvec4(low, high, prefix, read_value);
}

#endif
