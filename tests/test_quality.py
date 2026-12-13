import io
import unittest
from PIL import Image, ImageDraw
from studio.quality import compare_images
from studio.workflows import product_graph


def encoded(image):
    file = io.BytesIO()
    image.save(file, format="PNG")
    file.seek(0)
    return file


class ChangeChecks(unittest.TestCase):
    def test_tiny_global_color_shift_is_not_proof_of_material_application(self):
        source = Image.new('RGB', (128, 128), (100, 100, 100))
        result = Image.new('RGB', (128, 128), (102, 102, 102))
        check = compare_images(encoded(source), encoded(result))
        self.assertEqual(check['status'], 'review_needed')
        self.assertEqual(check['mean_absolute_rgb_difference'], 2)
        self.assertEqual(check['strong_pixel_change_percent'], 0)

    def test_visible_local_accent_is_change_but_not_verified_material(self):
        source = Image.new('RGB', (128, 128), 'white')
        result = source.copy()
        ImageDraw.Draw(result).rectangle((30, 40, 45, 60), fill='black')
        check = compare_images(encoded(source), encoded(result))
        self.assertEqual(check['status'], 'change_detected')
        self.assertEqual(check['warning'], '')
        self.assertIn('not materials', check['limitation'])

    def test_size_mismatch_needs_review(self):
        self.assertEqual(compare_images(encoded(Image.new('RGB', (64, 64))),
                                        encoded(Image.new('RGB', (64, 96))))['status'], 'review_needed')

    def test_legacy_partial_denoise_keeps_source_latent_and_default_cache(self):
        graph = product_graph('design.png', 'w.png', 'm.png', 'edit', 1, 'test', source_denoise=.60)
        self.assertEqual(graph['9']['inputs']['denoise'], .60)
        self.assertEqual(graph['9']['inputs']['latent_image'], ['studio_source_latent', 0])
        self.assertEqual(graph['8']['inputs']['device'], 'auto')
        with self.assertRaises(ValueError):
            product_graph('design.png', 'w.png', 'm.png', 'edit', 1, 'test', cache_device='unknown')
