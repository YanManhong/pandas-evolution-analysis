import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

SCRIPT=Path(__file__).resolve().parents[1]/'src/analysis/run_analysis.py'


class PipelineTests(unittest.TestCase):
    def test_pipeline_refuses_unverified_git_history_before_export(self):
        self.assertTrue(SCRIPT.exists(), '分析入口尚未实现')
        spec=importlib.util.spec_from_file_location('pipeline',SCRIPT)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=root/'data';(data/'raw').mkdir(parents=True)
            (data/'raw/git_verification.json').write_text(json.dumps({'status':'mismatch'}),encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError,'Git'):
                module.run(data,root/'results')
            self.assertFalse((root/'results').exists())


if __name__=='__main__':unittest.main()
