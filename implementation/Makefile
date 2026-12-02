# Build outside the synchronized source tree by default.
BUILD ?= $(if $(TMPDIR),$(TMPDIR),$(HOME)/.cache)/xps9520-native
CC ?= cc
PYTHON ?= python3
CFLAGS ?= -O3
WARN := -std=c11 -Wall -Wextra -Wpedantic -Werror -fno-fast-math
PROFILE := ../windows-dsp-parameters.json
LV2 := $(BUILD)/xps9520.lv2
ENGINE := engine/dsp.c engine/lv2.c
HEADERS := engine/dsp.h engine/vendor/lv2/core/lv2.h $(BUILD)/profile.h

.PHONY: all test check check-host-volume compare
all: $(LV2)/xps9520.so $(LV2)/manifest.ttl $(LV2)/xps9520.ttl $(BUILD)/render

$(BUILD)/profile.h: engine/profile.py $(PROFILE)
	mkdir -p "$(BUILD)"
	$(PYTHON) engine/profile.py "$(PROFILE)" "$@"

$(LV2)/xps9520.so: $(ENGINE) $(HEADERS)
	mkdir -p "$(LV2)"
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -I"$(BUILD)" -Iengine/vendor -fPIC -fvisibility=hidden -shared $(ENGINE) $(LDFLAGS) -lm -o "$@"

$(LV2)/%.ttl: engine/%.ttl
	mkdir -p "$(LV2)"
	cp "$<" "$@"

$(BUILD)/render: engine/render.c $(ENGINE) $(HEADERS)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -I"$(BUILD)" -Iengine/vendor engine/render.c $(ENGINE) $(LDFLAGS) -lm -o "$@"

test: all
	$(PYTHON) tests/test_dsp.py "$(BUILD)/render" "$(LV2)/xps9520.so"
	$(PYTHON) -B tests/test_lifecycle.py

check: test
	dbus-run-session -- $(PYTHON) tests/test_pipewire.py "$(BUILD)"
	dbus-run-session -- $(PYTHON) -B tests/test_routing.py "$(BUILD)"

check-host-volume: all
	dbus-run-session -- $(PYTHON) -B tests/test_host_volume.py "$(BUILD)"

compare: all
	$(PYTHON) tests/compare_reference.py "$(BUILD)/render"
