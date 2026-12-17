.DEFAULT_GOAL := help

VOICE ?= Mitra
RECORDINGS ?= VoiceRecordings/$(VOICE)
DATA ?= data/$(VOICE)
MANIFEST ?= $(DATA)/manifest.jsonl
RUN ?= runs/$(shell printf '%s' $(call quote,$(VOICE)) | tr '[:upper:]' '[:lower:]')
ADAPTER ?= $(RUN)/final_adapter
CHECKPOINT ?= $(RUN)/checkpoints/adapter-interrupted
OUT ?= output/$(VOICE).wav
EVAL_OUT ?= output/$(notdir $(RUN))-evaluation
VENV ?= .venv
PYTHON ?= python3
CLI ?= $(VENV)/bin/voiceu

# Shell-quote one argument, including paths and text containing apostrophes.
quote = '$(subst ','"'"',$(1))'
option = $(if $(strip $(2)),$(1) $(call quote,$(2)))
voiceu = $(call quote,$(CLI))

.PHONY: help setup dev build mac test release ui prepare train resume speak evaluate bind-voice args

help:
	@printf '%s\n' \
	  'make setup                                    Install into .venv' \
	  'make dev                                      Start Speak4U on port 8766 (override PORT)' \
	  'make build                                    Build the wheel and Mac launcher ZIP in dist/' \
	  'make mac                                      Build Speak4U.app, installer DMG and engine archive' \
	  'make test                                     Run Python and JavaScript tests' \
	  'make release                                  Build, test and verify local release packages' \
	  'make ui                                       Start original Voiceu Studio on port 8765' \
	  'make prepare                                  Segment and transcribe recordings' \
	  'make train STEPS=200                          Train an adapter' \
	  'make resume STEPS=50                          Continue from CHECKPOINT' \
	  'make speak TEXT="Hello" OUT=hello.wav          Speak with the selected adapter' \
	  'make speak TEXT_FILE=script.txt                Speak text from a file' \
	  'make evaluate                                 Compare held-out speech' \
	  'make bind-voice REFERENCE=clip.wav             Set the voice for an older adapter' \
	  'make args CMD=train                            Show all CLI flags for a command' \
	  '' \
	  'Default voice: Mitra. Use VOICE=Name to switch folders or RUN=runs/new-run to choose a run.' \
	  'Use ADAPTER= REFERENCE=clip.wav with speak for zero-shot cloning.' \
	  'Use OFFLINE=1 after the models are cached.'

setup:
	$(call quote,$(PYTHON)) -m venv $(call quote,$(VENV))
	$(call quote,$(VENV)/bin/python) -m pip install "setuptools>=77" -e .

dev:
	$(call quote,$(VENV)/bin/python) -m packages.training --port $(call quote,$(or $(PORT),8766)) $(call option,--workspace,$(WORKSPACE))

build:
	$(call quote,$(VENV)/bin/python) scripts/package_release.py

test:
	$(call quote,$(VENV)/bin/python) -m unittest discover -v -s tests
	node --test tests/*.test.* packages/reactive-ui/test/reactive.test.js

mac: build
	$(call quote,$(VENV)/bin/python) scripts/package_macos.py

release: mac test
	$(call quote,$(VENV)/bin/python) scripts/check_release.py

ui:
	$(call quote,$(VENV)/bin/python) -m voiceu.web --port $(call quote,$(or $(PORT),8765))

ifeq ($(OFFLINE),1)
export HF_HUB_OFFLINE := 1
endif

prepare:
	$(voiceu) prepare $(call quote,$(RECORDINGS)) $(call quote,$(DATA)) \
	  $(call option,--clip-seconds,$(CLIP_SECONDS)) $(call option,--min-seconds,$(MIN_SECONDS)) \
	  $(call option,--overlap,$(OVERLAP)) $(call option,--validation-percent,$(VALIDATION_PERCENT)) \
	  $(call option,--language,$(LANGUAGE)) $(call option,--whisper-model,$(WHISPER_MODEL)) \
	  $(if $(filter 1,$(NO_TRANSCRIBE)),--no-transcribe)

train_options = $(call option,--steps,$(STEPS)) $(call option,--rank,$(RANK)) \
	$(call option,--batch-size,$(BATCH_SIZE)) $(call option,--learning-rate,$(LEARNING_RATE)) \
	$(call option,--gradient-accumulation,$(GRADIENT_ACCUMULATION)) \
	$(call option,--max-seq-length,$(MAX_SEQ_LENGTH)) $(call option,--model,$(MODEL))

train:
	$(voiceu) train $(call quote,$(MANIFEST)) $(call quote,$(RUN)) $(train_options)

resume:
	$(voiceu) train $(call quote,$(MANIFEST)) $(call quote,$(RUN)) $(train_options) \
	  --resume $(call quote,$(CHECKPOINT))

speak:
	@text=$(call quote,$(value TEXT)); \
	if [ -n $(call quote,$(TEXT_FILE)) ]; then text=$$(cat $(call quote,$(TEXT_FILE))) || exit; fi; \
	if [ -z "$$text" ]; then printf '%s\n' 'Set TEXT="What to say" or TEXT_FILE=script.txt.' >&2; exit 2; fi; \
	mkdir -p -- "$$(dirname -- $(call quote,$(OUT)))" || exit; \
	$(voiceu) speak "$$text" $(call quote,$(OUT)) \
	  $(call option,--adapter,$(ADAPTER)) $(call option,--reference,$(REFERENCE)) \
	  $(call option,--reference-text,$(value REFERENCE_TEXT)) $(call option,--speaker,$(SPEAKER)) \
	  $(call option,--pronunciation,$(value PRONUNCIATION)) $(if $(filter 1,$(LONGER_PHRASES)),--longer-phrases) \
	  $(call option,--max-tokens,$(MAX_TOKENS)) $(call option,--max-seq-length,$(MAX_SEQ_LENGTH)) \
	  $(call option,--model,$(MODEL))

evaluate:
	$(voiceu) evaluate $(call quote,$(MANIFEST)) $(call quote,$(ADAPTER)) $(call quote,$(EVAL_OUT)) \
	  $(call option,--max-seq-length,$(MAX_SEQ_LENGTH)) $(call option,--model,$(MODEL))

bind-voice:
	@if [ -z $(call quote,$(REFERENCE)) ]; then printf '%s\n' 'Set REFERENCE=path/to/clip.wav.' >&2; exit 2; fi
	$(voiceu) bind-voice $(call quote,$(ADAPTER)) $(call quote,$(REFERENCE)) $(call option,--model,$(MODEL))

args:
	$(voiceu) $(if $(strip $(CMD)),$(call quote,$(CMD))) --help
