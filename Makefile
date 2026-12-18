test:
	python -m pytest -q
	cargo test --locked --manifest-path clients/Cargo.toml --release

