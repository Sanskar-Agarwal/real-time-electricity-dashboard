PYTHON ?= python3

.PHONY: install lint format typecheck test check

install:
	$(PYTHON) -m pip install -e ".[dev,server]"

lint:
	ruff check .
	ruff format --check .

format:
	ruff format .
	ruff check --fix .

typecheck:
	mypy

test:
	pytest --cov --cov-report=term

check: lint typecheck test

.PHONY: up down logs

up:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f
