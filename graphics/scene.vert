#version 450
layout(set=2, binding=0, std140) uniform Geometry { vec4 points[3]; vec4 tint; } geometry;
void main() {
    gl_Position = vec4(geometry.points[gl_VertexIndex].xy, 0.0, 1.0);
}
