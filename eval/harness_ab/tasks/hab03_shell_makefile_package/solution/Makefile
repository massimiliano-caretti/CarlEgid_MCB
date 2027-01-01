VERSION := $(shell cat VERSION)
NAME := notekit-$(VERSION)

.PHONY: dist check clean

dist:
	mkdir -p dist/stage/$(NAME)
	cp -r src README.md dist/stage/$(NAME)/
	find dist/stage -name __pycache__ -type d -prune -exec rm -rf {} +
	tar -czf dist/$(NAME).tar.gz -C dist/stage $(NAME)
	rm -rf dist/stage

check:
	python3 -m compileall -q src

clean:
	rm -rf dist
