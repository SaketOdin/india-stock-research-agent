.PHONY: install lint test eval eval-live run worker demo batch mcp up down

install:
	pip install -e ".[dev,mcp]"

lint:
	ruff check . && mypy app

test:
	pytest -q

eval:
	python -m evals.run_eval

eval-live:
	python -m evals.run_eval --live

run:
	uvicorn app.main:app --reload

worker:
	python -m app.worker

demo:
	isra research TCS -q "Compare TCS with its peers: performance, valuation and ownership"

batch:
	isra batch TCS INFY RELIANCE HDFCBANK ITC DEMOINFRA

mcp:
	python -m app.mcp_server

up:
	docker compose up --build -d

down:
	docker compose down -v
