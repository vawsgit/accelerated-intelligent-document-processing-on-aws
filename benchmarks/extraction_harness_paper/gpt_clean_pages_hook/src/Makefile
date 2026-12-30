build-HookFunction:
	uv pip install --target "$(ARTIFACTS_DIR)" --python-platform aarch64-manylinux_2_28 --python-version 3.13 --only-binary :all: -r requirements.txt
	cp index.py "$(ARTIFACTS_DIR)/"
