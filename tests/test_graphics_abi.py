import unittest

from runtime.graphics_abi import GraphicsSession


class GraphicsAbiTests(unittest.TestCase):
    def test_released_handles_preserve_recorded_data_until_backend_finishes(self):
        session = GraphicsSession(byte_budget=6)
        shader = session.upload("shader", b"vs")
        texture = session.upload("texture", b"tx")
        indices = session.upload("index", b"\x00\x00", index_width=2)
        pipeline = session.create_pipeline(shader)
        descriptor = session.create_descriptor(texture)
        for handle in shader, texture:
            session.release(handle)
        session.draw_indexed(pipeline, descriptor, indices, count=1, first=0, base_vertex=-1)
        for handle in pipeline, descriptor, indices:
            session.release(handle)
        with self.assertRaisesRegex(ValueError, "budget"):
            session.upload("texture", b"x")

        def submit(draws):
            draw, = draws
            self.assertEqual(draw.pipeline.source.data, b"vs")
            self.assertEqual(draw.descriptor.source.data, b"tx")
            self.assertEqual(draw.index_buffer.data, b"\x00\x00")
            self.assertEqual(draw.base_vertex, -1)
            with self.assertRaisesRegex(RuntimeError, "in progress"):
                session.upload("texture", b"x")
            raise RuntimeError("backend failure")

        with self.assertRaisesRegex(RuntimeError, "backend failure"):
            session.present(submit)
        fresh = session.upload("index", bytes(6), index_width=2)
        self.assertGreater(fresh, indices)
        with self.assertRaisesRegex(ValueError, "Invalid index handle"):
            session.draw_indexed(pipeline, descriptor, indices, count=1, first=0, base_vertex=0)
        with self.assertRaisesRegex(ValueError, "No recorded draws"):
            session.present(submit)
