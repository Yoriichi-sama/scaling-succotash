import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from studio.gpu_handoff import require_gpu_memory
from studio.vision_runtime import assess_many, invoke
from studio import workflows


class PerformanceTests(unittest.TestCase):
    def test_gpu_ready_does_not_unload_models(self):
        torch=SimpleNamespace(cuda=Mock())
        torch.cuda.is_available.return_value=True
        torch.cuda.mem_get_info.return_value=(100,200)
        with patch('studio.gpu_handoff.requests.post') as post:
            self.assertEqual(require_gpu_memory(torch,50),100)
            post.assert_not_called()

    def test_gpu_handoff_waits_for_memory_not_http_success(self):
        torch=SimpleNamespace(cuda=Mock())
        torch.cuda.is_available.return_value=True
        torch.cuda.mem_get_info.side_effect=[(10,200),(10,200),(100,200)]
        response=Mock();response.json.return_value={'queue_running':[],'queue_pending':[]}
        with patch('studio.gpu_handoff.requests.get',return_value=response), patch('studio.gpu_handoff.requests.post',return_value=response) as post, patch('studio.gpu_handoff.time.sleep') as sleep:
            self.assertEqual(require_gpu_memory(torch,50),100)
            post.assert_called_once();sleep.assert_called_once()

    def test_gpu_handoff_refuses_busy_queue_and_cpu(self):
        torch=SimpleNamespace(cuda=Mock())
        torch.cuda.is_available.return_value=False
        with self.assertRaisesRegex(RuntimeError,'CUDA'):require_gpu_memory(torch,50)
        torch.cuda.is_available.return_value=True
        torch.cuda.mem_get_info.return_value=(10,200)
        response=Mock();response.json.return_value={'queue_running':[1]}
        with patch('studio.gpu_handoff.requests.get',return_value=response), patch('studio.gpu_handoff.requests.post') as post:
            with self.assertRaisesRegex(RuntimeError,'busy'):require_gpu_memory(torch,50)
            post.assert_not_called()

    def test_gpu_handoff_times_out_without_cpu_fallback(self):
        torch=SimpleNamespace(cuda=Mock())
        torch.cuda.is_available.return_value=True
        torch.cuda.mem_get_info.return_value=(10,200)
        response=Mock();response.json.return_value={}
        with patch('studio.gpu_handoff.requests.get',return_value=response),patch('studio.gpu_handoff.requests.post',return_value=response),patch('studio.gpu_handoff.time.monotonic',side_effect=[0,100]):
            with self.assertRaisesRegex(RuntimeError,'No CPU fallback'):require_gpu_memory(torch,50)

    def test_batch_cache_reuses_results_and_invalidates_only_changed_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);a=root/'a';b=root/'b';a.write_bytes(b'a');b.write_bytes(b'b')
            checks=[('a',[a],'check'),('b',[b],'check')]
            good={'confidence':'high','issues':[]}
            with patch('studio.vision_runtime.invoke',return_value={'assessments':[good,good]}) as worker:
                self.assertEqual(set(assess_many(root,checks)),{'a','b'})
                assess_many(root,checks);worker.assert_called_once()
                a.write_bytes(b'changed');worker.return_value={'assessments':[good]}
                assess_many(root,checks)
                self.assertEqual(len(worker.call_args.args[2]['checks']),1)

    def test_new_graph_defaults_bf16_and_40_but_cleanup_stays_25(self):
        graph=workflows.v18_edit_graph('x','prompt',1,512,512,'design')
        self.assertEqual(graph['1']['inputs']['precision'],'bf16')
        self.assertEqual(graph['11']['inputs']['steps'],40)
        graph=workflows.v18_edit_graph('x','prompt',1,512,512,'cleanup',cleanup=True,steps=70)
        self.assertEqual(graph['11']['inputs']['steps'],25)

    def test_worker_timeout_is_recorded(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);python=root/'python';python.touch()
            with patch.dict(os.environ,{'QWEN_VL_PYTHON':str(python)}),patch('studio.vision_runtime.subprocess.run',side_effect=subprocess.TimeoutExpired('worker',1)):
                with self.assertRaises(subprocess.TimeoutExpired):invoke(root,'assess',{})
            entry=json.loads((root/'gpu_execution.jsonl').read_text())
            self.assertFalse(entry['finished']);self.assertIsNone(entry['exit_code'])

    def test_enable_profile_deduplicates_settings_preserves_other_values_and_is_idempotent(self):
        import importlib.util
        path=Path(__file__).resolve().parents[1]/'scripts/enable_performance.py'
        spec=importlib.util.spec_from_file_location('enable_perf',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);original='DATA_DIR=/custom\nQWEN2511_PRECISION=fp32\nexport QWEN2511_PRECISION=fp32\n'
            (root/'.env').write_text(original)
            backup=module.enable(root)
            self.assertEqual(backup.read_text(),original)
            text=(root/'.env').read_text()
            self.assertEqual(text.count('QWEN2511_PRECISION='),1)
            self.assertIn('QWEN2511_PRECISION=bf16',text)
            self.assertIn('DATA_DIR=/custom',text)
            self.assertIsNone(module.enable(root))
