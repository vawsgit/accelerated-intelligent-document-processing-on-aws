# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

# The emulator tests. Run them from the root of the checkout to test, which may be any
# worktree:
#
#   make -f <path to internal>/emulator/Makefile emulator-test

EMULATOR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
# The checkout under test: the current directory, or the one that holds internal/.
CHECKOUT ?= $(if $(wildcard $(CURDIR)/template.yaml),$(CURDIR),$(abspath $(EMULATOR)/../..))
PYTHON := $(EMULATOR)/.venv/bin/python
# An Intel uv on an Apple silicon Mac would otherwise pick an Intel Python, for which some
# packages have no wheel.
PYTHON_VERSION := $(if $(filter Darwin-arm64,$(shell uname -s)-$(shell uname -m)),cpython-3.12-macos-aarch64,3.12)
# The web_ui theme builds the web UI, which needs Node 26. One that nvm installed is used
# even when it is not the shell's default.
NODE := $(lastword $(sort $(wildcard $(HOME)/.nvm/versions/node/v26.*/bin)))
export PATH := $(if $(NODE),$(NODE):)$(PATH)

# PYTEST_HERMETIC: no AWS credentials, and the packages of the checkout under test.
include $(CHECKOUT)/make/hermetic_aws.mk

TESTS := $(EMULATOR)/tests
# Where `make test` puts its own JUnit reports. Git ignores the folder.
JUNIT := $(CHECKOUT)/test-reports/emulator-tests.xml
EMULATOR_PYTEST = IDP_CHECKOUT=$(CHECKOUT) $(PYTEST_HERMETIC) -c $(TESTS)/pytest.ini

.PHONY: help emulator-setup emulator-test emulator-test-list emulator-test-stop emulator-check
.DEFAULT_GOAL := help

help: ## List the targets
	@grep -E '^[a-z-]+:.*## ' $(EMULATOR)/Makefile | sed -E 's/:.*## /: /'

emulator-setup: ## Create the Python environment and install the browser, both inside internal/emulator/
	uv venv --python $(PYTHON_VERSION) --clear $(EMULATOR)/.venv
	VIRTUAL_ENV=$(EMULATOR)/.venv $(MAKE) -C $(EMULATOR)/../.. install-first-party PIP="uv pip" PYTHON=$(PYTHON)
	VIRTUAL_ENV=$(EMULATOR)/.venv uv pip install -r $(TESTS)/requirements-browser.txt
	PLAYWRIGHT_BROWSERS_PATH=$(EMULATOR)/scratch/browsers $(PYTHON) -m playwright install --only-shell chromium

emulator-test: ## Run the tests (ONLY=<theme>, <scenario> or <theme>/<scenario>; KEEP=1 leaves the stack for the next run)
	@rm -f $(JUNIT) # so that a run that is stopped does not leave an earlier run's report
	$(EMULATOR_PYTEST) $(TESTS) --junitxml=$(JUNIT) $(if $(ONLY),--only "$(ONLY)",) $(if $(KEEP),--keep,)

emulator-test-list: ## List the themes and scenarios
	@$(EMULATOR_PYTEST) $(TESTS) --scenarios

emulator-test-stop: ## Remove the emulator that KEEP=1 left running
	docker rm --force --volumes idp-emulator-tests

emulator-check: ## Check the harness and the folder layout, without Docker
	$(EMULATOR_PYTEST) $(EMULATOR)/checks
