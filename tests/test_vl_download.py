import os
import runpy
import types
import unittest
from pathlib import Path
from unittest.mock import patch


class DownloadFallbackTests(unittest.TestCase):
    def run_script(self, enabled, installed, name='download_vl.py'):
        hub = types.ModuleType('huggingface_hub')
        hub.snapshot_download = lambda **kwargs: None
        hub.hf_hub_download = lambda **kwargs: None
        hub.HfApi = object
        script = Path(__file__).resolve().parents[1] / 'scripts' / name
        with patch.dict(os.environ, {'HF_HUB_ENABLE_HF_TRANSFER': enabled}), \
             patch.dict('sys.modules', {'huggingface_hub': hub}), \
             patch('importlib.util.find_spec', return_value=object() if installed else None):
            runpy.run_path(str(script))
            return os.environ['HF_HUB_ENABLE_HF_TRANSFER']

    def test_missing_optional_downloader_falls_back_before_hub_import(self):
        self.assertEqual(self.run_script('1', False), '0')
        self.assertEqual(self.run_script('true', False), '0')

    def test_existing_downloader_or_disabled_flag_keeps_user_setting(self):
        self.assertEqual(self.run_script('1', True), '1')
        self.assertEqual(self.run_script('0', False), '0')

    def test_image_and_video_downloader_also_handles_template_flag(self):
        self.assertEqual(self.run_script('1', False, 'download_models.py'), '0')
        self.assertEqual(self.run_script('1', True, 'download_models.py'), '1')
        self.assertEqual(self.run_script('0', False, 'download_models.py'), '0')


if __name__ == '__main__':
    unittest.main()
