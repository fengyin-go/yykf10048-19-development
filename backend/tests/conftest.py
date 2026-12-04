"""测试隔离：在导入应用代码前把 SQLite 仓库指到临时测试库。"""
import os
import tempfile

_dir = tempfile.mkdtemp(prefix="workbench-test-")
os.environ.setdefault("WORKBENCH_DB", os.path.join(_dir, "test.sqlite3"))
