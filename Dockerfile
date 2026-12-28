FROM python:3.13-slim
WORKDIR /app
COPY guardian/ /app/guardian/
COPY run.py /app/
# ZIP extraction can leave root-owned source unreadable by the runtime user.
RUN chmod 0555 /app/guardian && chmod 0444 /app/run.py /app/guardian/*.py /app/guardian/monitor.css
USER 65532:65532
ENTRYPOINT ["python", "-I", "-B", "/app/run.py", "--configured"]
