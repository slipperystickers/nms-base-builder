"""Check the inventory atlas orientation, sampling and redraw cache without a GPU."""
import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

import numpy as np

PACKAGE = '_ship_icon_atlas_tests'
editor = types.ModuleType(PACKAGE)
editor.__path__ = [str(Path(__file__).resolve().parents[1] / 'src/addons/no_mans_sky_base_builder/save_editor')]
sys.modules[PACKAGE] = editor
atlas = importlib.import_module(PACKAGE + '.ship_icon_atlas')


class ShipIconAtlasTests(unittest.TestCase):
    def tearDown(self):
        atlas.art.clear_cache()

    def test_mixed_sizes_preserve_bottom_up_rows_alpha_and_texel_centres(self):
        small = bytes((190, 201, 232, 21))
        large = bytes(range(16))
        pixels, bounds = atlas.pack_pixels({'large': (2, 2, large), 'small': (1, 1, small)})
        self.assertEqual(pixels.shape, (2, 4, 4))
        self.assertEqual(pixels[:, :2].tobytes(), large)
        self.assertEqual(pixels[0, 2].tobytes(), small)
        self.assertTrue(np.all(pixels[1, 2:] == 0))
        self.assertEqual(bounds['large'], (.125, .25, .375, .75))
        self.assertEqual(bounds['small'], (.625, .25, .625, .25))
        self.assertEqual(atlas.pack_pixels({}), (None, {}))

    def test_real_item_keys_share_one_upload_until_new_art_appears(self):
        session = {}
        def slot(kind, identifier):
            return (atlas.art.icon_key(kind, identifier), kind, identifier, 4, 12, 48)
        drive = slot('Technology', '^HYPERDRIVE')
        module = slot('Technology', '^CV_PULSE2#31810')
        rerolled = slot('Technology', '^CV_PULSE2#12345')
        casing = slot('Product', '^CASING')
        gpu = mock.Mock()
        with mock.patch.dict(sys.modules, gpu=gpu):
            first = atlas.for_grid(session, [drive, module, rerolled])
            self.assertIs(first['texture'], gpu.types.GPUTexture.return_value)
            self.assertEqual(set(first['bounds']), {drive[0], module[0]})
            self.assertEqual(gpu.types.GPUTexture.call_args.args[0], (256, 128))
            self.assertEqual(gpu.types.GPUTexture.call_count, 1)
            self.assertIs(first, atlas.for_grid(session, [rerolled, drive]))
            self.assertIs(first, atlas.for_grid(session, [module]))
            self.assertEqual(gpu.types.GPUTexture.call_count, 1)
            second = atlas.for_grid(session, [casing, drive])
            self.assertIs(session['inventory_icon_atlas'], second)
            self.assertEqual(set(second['bounds']), {casing[0], drive[0]})
            self.assertEqual(gpu.types.GPUTexture.call_count, 2)

    def test_grid_decodes_the_resolved_hull_variant(self):
        module = '^CV_PULSE2#31810'
        alternate = atlas.art.corvette_overrides([{'ObjectID': '^B_TRU_A'}])
        key = atlas.art.icon_key('Technology', module, alternate)
        self.assertNotEqual(key, atlas.art.icon_key('Technology', module))
        session = {}
        gpu = mock.Mock()
        with mock.patch.dict(sys.modules, gpu=gpu), mock.patch.object(
                atlas.art, 'pixels_for_key', wraps=atlas.art.pixels_for_key) as decode:
            view = atlas.for_grid(session, [(key, 'Technology', module, 0, 0, 64)])
            decode.assert_called_once_with(key)
            self.assertIn(key, view['bounds'])


if __name__ == '__main__':
    unittest.main()
