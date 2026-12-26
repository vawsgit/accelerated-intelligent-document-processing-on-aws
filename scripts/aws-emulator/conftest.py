# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Share the data that botocore parses between the AWS sessions of one run.

The repository's root ``conftest.py`` does this for most suites. pytest does not load it
here, because this folder has its own ``pytest.ini``. This is not in
``tests/conftest.py``, because ``scripts/tests/test_shared_botocore_cache.py`` loads
each file that does this, and the fixtures there start the emulator.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from shared_botocore_cache import fixture, install  # noqa: E402

install()
shared_botocore_data = fixture()
