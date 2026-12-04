FROM nvcr.io/nvidia/auto-ontology:1.3.0
COPY compiler /app/compiler
COPY realbench /app/realbench
ENTRYPOINT ["python", "-m", "compiler.server"]
