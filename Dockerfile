# DevSquad AI — Application Dockerfile
FROM python:3.11-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application
COPY . .

# Create workspace directory
RUN mkdir -p workspace database

# Non-root user for security
RUN useradd -m -u 1000 devsquad && chown -R devsquad:devsquad /app
USER devsquad

EXPOSE 5001

CMD ["python", "app.py"]
