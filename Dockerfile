# Use Python 3.12 slim image
FROM python:3.12-slim

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    openssh-client \
    sshpass \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application files
COPY control_bot.py .

# Create volume mount point for config
VOLUME ["/app/config"]

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV CONFIG_PATH=/app/config/config.json

# Create startup script with auto-restart functionality
RUN echo '#!/bin/bash\n\
    echo "Starting OpenWRT Parental Control Bot..."\n\
    while true; do\n\
    echo "$(date): Starting bot..."\n\
    python control_bot.py\n\
    exit_code=$?\n\
    echo "$(date): Bot stopped with exit code $exit_code"\n\
    if [ $exit_code -eq 0 ]; then\n\
    echo "$(date): Bot stopped gracefully, exiting..."\n\
    break\n\
    else\n\
    echo "$(date): Bot crashed, restarting in 5 seconds..."\n\
    sleep 5\n\
    fi\n\
    done' > /app/start.sh && chmod +x /app/start.sh

# Expose port (optional, for health checks)
EXPOSE 8080

# Health check
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import os; exit(0 if os.path.exists('/app/config/config.json') else 1)"

# Run the startup script
CMD ["/app/start.sh"]
