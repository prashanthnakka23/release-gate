.PHONY: demo test examples docker k8s

demo:
	python3 gate.py --demo

test:
	python3 -m unittest discover -s tests -v

examples:
	python3 scripts/make_examples.py

docker:
	docker build -t release-gate .
	docker run --rm release-gate

k8s:
	kubectl kustomize deploy/k8s/overlays/canary
