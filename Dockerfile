# The gate as a container, so it runs the same in CI, on a laptop, or inside a
# customer's cluster where you cannot pip install anything.
FROM python:3.12-slim
RUN useradd --create-home --uid 10001 gate
WORKDIR /app
COPY gate/ gate/
COPY gate.py contract.json policy.json ./
COPY examples/ examples/
USER gate
ENTRYPOINT ["python", "gate.py"]
CMD ["--demo"]
