# LED Raster Designer - Build System
#
# macOS:   Open Terminal, cd to this folder, type: make mac
# Windows: double-click "Build Windows.bat" (this Makefile is macOS only -
#          PYTHON below is a POSIX venv path, so a Windows venv, which puts
#          python.exe in .venv/Scripts, could never have run these targets).

.PHONY: deps mac clean

VENV := .venv
PYTHON := $(VENV)/bin/python3
PIP := $(VENV)/bin/pip

# The venv is built on the Python the release is built on
# (.github/workflows/release.yml), not on whatever `python3` happens to be.
# The pins in src/requirements.txt only install on some Pythons (pygame
# 2.6.1 has wheels for 3.11 to 3.13, pythonnet 3.1.0 stops before 3.15), so
# a venv from a newer Homebrew python3 failed in `pip install`.
PY_VERSION := 3.11

$(VENV):
	@if command -v python$(PY_VERSION) >/dev/null 2>&1; then \
		python$(PY_VERSION) -m venv $(VENV); \
	elif command -v uv >/dev/null 2>&1; then \
		uv venv --seed --python $(PY_VERSION) $(VENV); \
	else \
		echo "Python $(PY_VERSION) not found. Install it (python.org, or"; \
		echo "'brew install python@$(PY_VERSION)'), or install uv, then run 'make mac' again."; \
		exit 1; \
	fi

deps: $(VENV)
	@$(PYTHON) -c 'import sys; sys.exit("$(VENV) is Python %d.%d, not $(PY_VERSION): run \"make clean\", then \"make mac\" again." % sys.version_info[:2] if "%d.%d" % sys.version_info[:2] != "$(PY_VERSION)" else 0)'
	$(PIP) install -r src/requirements.txt
	$(PIP) install pyinstaller

mac: deps
	# rumps, not pystray: launcher_mac.py imports rumps for the menu bar
	# (src/launcher_mac.py), and release.yml installs rumps for the macOS
	# build. pystray is the WINDOWS tray dependency - installing it here
	# produced a local build with its menu-bar dependency missing.
	$(PIP) install rumps
	@echo "============================================================"
	@echo "Building LED Raster Designer for macOS..."
	@echo "============================================================"
	cd src && "$(CURDIR)/$(PYTHON)" -m PyInstaller led_raster_designer.spec --noconfirm
	@echo ""
	@echo "Moving app to main folder..."
	cp -R "src/dist/LED Raster Designer.app" "./LED Raster Designer.app"
	@echo ""
	@echo "============================================================"
	@echo "DONE! Double-click LED Raster Designer.app to launch."
	@echo "============================================================"

clean:
	rm -rf src/build src/dist src/__pycache__
	rm -rf "LED Raster Designer.app" "LED Raster Designer App"
	rm -rf $(VENV)
	rm -f *.zip
