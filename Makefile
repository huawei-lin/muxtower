.PHONY: glyphs contract contract-check check wheel site site-deploy public-app

contract:
	cd daemon && PYTHONPATH=src poetry run python -c "from muxtower.cli.serve import print_openapi; print_openapi()" > ../openapi.json
	cd app && npm run --silent gen:api
	cd glasses && npm run --silent gen:api

contract-check: contract
	git diff --exit-code -- openapi.json app/src/lib/api/schema.d.ts glasses/src/hub/schema.d.ts

check:
	python3 scripts/check-private.py
	python3 scripts/check-agent-homes.py
	python3 scripts/check-runtime-names.py
	python3 scripts/check-runtime-names.py --self-test
	python3 scripts/check-daemon-writes.py
	python3 scripts/check-daemon-writes.py --self-test
	python3 scripts/check-screen-positions.py
	python3 scripts/check-screen-positions.py --self-test
	python3 -I scripts/homebrew/render.py --self-test
	cd daemon && poetry run ruff check . && poetry run ruff format --check . && poetry run mypy src && poetry run pytest -q
	cd daemon && poetry run python -I ../scripts/homebrew/newer.py --self-test
	cd app && npm run lint && npm run typecheck && npm test
	cd glasses && npm run lint && npm run typecheck && npm test
	cd site && npm run check
	$(MAKE) contract-check

# The terminal suite (app/e2e: glyphs, selection): every fixture drawn at phone and desktop widths and
# three pixel densities, checked in screenshots. About half a minute: CI runs it before every release.
glyphs:
	cd app && npx playwright install $(if $(CI),--with-deps,) chromium && npm run e2e:glyphs

wheel:
	cd app && npm ci && npm run build
	cd glasses && npm ci && npm run build
	rm -rf daemon/src/muxtower/web && cp -r app/dist daemon/src/muxtower/web
	cp -r glasses/dist daemon/src/muxtower/web/g2
	cd daemon && poetry build

# The website, with the app's demo build inside: site/dist (site/AGENTS.md).
site:
	cd app && npm ci
	cd site && npm ci && npm run build

# Deploy the website (site/deploy/): tagged releases only, like public-app. Its hostname comes from
# MUXTOWER_SITE_DOMAIN and the public app's link from MUXTOWER_SITE_APP_URL (unset: workers.dev, no link).
site-deploy:
	@git describe --exact-match --tags HEAD >/dev/null 2>&1 || { echo "site-deploy deploys tagged releases only: check out a vX.Y.Z tag"; exit 1; }
	@git diff --quiet HEAD -- || { echo "site-deploy deploys the tag as it is: the working tree has uncommitted changes"; exit 1; }
	$(MAKE) site
	cd site/deploy && npm ci && npx cf deploy

# The public hosted copy of the web app (app/deploy/): tagged releases only, and no preset daemons, since
# anyone can load it. Its hostname comes from MUXTOWER_APP_DOMAIN at deploy time (unset: workers.dev).
public-app:
	@git describe --exact-match --tags HEAD >/dev/null 2>&1 || { echo "public-app deploys tagged releases only: check out a vX.Y.Z tag"; exit 1; }
	@git diff --quiet HEAD -- || { echo "public-app deploys the tag as it is: the working tree has uncommitted changes"; exit 1; }
	@test -z "$$MUXTOWER_APP_CONFIG" || { echo "the public app ships no preset daemons: unset MUXTOWER_APP_CONFIG"; exit 1; }
	cd app && npm ci && npm run build
	cd app/deploy && npm ci && npx cf deploy
