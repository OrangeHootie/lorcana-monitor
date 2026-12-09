import os
import pathlib
import subprocess
import tempfile
import unittest

class MetadataProofTests(unittest.TestCase):
    def test_scenarios(self):
        workflow = pathlib.Path(__file__).parent / ".github/workflows/organized-play-regression.yml"
        lines = workflow.read_text().splitlines()
        start = next(i for i, line in enumerate(lines) if line == "            proven=false")
        end = next(i for i in range(start+1, len(lines)) if lines[i] == "          fi")
        script = "\n".join(line[12:] for line in lines[start:end])
        for mode, expected in (("positive", ""), ("negative", "regression=true"), ("runs_error", "regression=true"), ("jobs_error", "regression=true")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                output = pathlib.Path(tmp) / "output"
                output.touch()
                stub = pathlib.Path(tmp) / "gh"
                stub.write_text('#!/bin/bash\nif [[ "$2" == */jobs ]]; then\n case "$MODE" in positive) echo true;; negative) echo false;; jobs_error) exit 1;; esac\nelse\n if [[ "$MODE" == runs_error ]]; then exit 1; fi\n echo 123\nfi\n')
                stub.chmod(0o755)
                env = dict(os.environ, PATH=tmp+os.pathsep+os.environ["PATH"], MODE=mode, GITHUB_OUTPUT=str(output), GITHUB_TOKEN="dummy", GITHUB_REPOSITORY="example/repo", BEFORE="abc")
                subprocess.run(["bash", "-eu", "-c", script], env=env, check=True)
                self.assertEqual(output.read_text().strip(), expected)

if __name__ == "__main__":
    unittest.main()
