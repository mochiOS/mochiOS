SDK_DIR ?= $(CURDIR)/packages
OUT ?= $(CURDIR)/out
MAKENSIS ?=
export SDK_DIR OUT MAKENSIS

powershell = powershell.exe -NoProfile -NonInteractive
ifeq ($(OS),Windows_NT)
  run = $(powershell) -File "$(1)" $(2)
else
  # The NSIS compiler and Windows PowerShell use a local Windows staging directory.
  export WSLENV := SDK_DIR/p:OUT/p:MAKENSIS/p:$(WSLENV)
  define run
	@set -eu; \
	temp=$$(wslpath -u "$$($(powershell) -Command '[IO.Path]::GetTempPath()' | tr -d '\r')"); \
	stage=$$(mktemp -d "$$temp/mochi-build.XXXXXXXX"); \
	trap 'rm -f -- "$$stage/"*.ps1 "$$stage/Store.cs" "$$stage/setup.nsi"; rmdir "$$stage"' EXIT; \
	cp *.ps1 Store.cs setup.nsi "$$stage/"; \
	$(powershell) -File "$$(wslpath -w "$$stage/$(1)")" $(2)
  endef
endif

.PHONY: all list test
all:
	$(call run,build.ps1)

list:
	$(call run,build.ps1,-List)

test:
	$(call run,test.ps1)
