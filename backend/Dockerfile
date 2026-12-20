FROM python:3.13-alpine
WORKDIR /app
COPY --chmod=644 gc_activation.py /app/gc_activation.py
USER 10001:10001
EXPOSE 8787
ENTRYPOINT ["python3", "/app/gc_activation.py"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8787"]
