# OpenWRT Parental Control Bot - Docker Deployment

This Docker setup provides automatic restart functionality and persistent configuration storage for the OpenWRT Parental Control Telegram bot.

## Features

- **Automatic Restart**: Bot automatically restarts if it crashes
- **Persistent Configuration**: `config.json` is stored in a Docker volume
- **SSH Key Support**: Mounts SSH keys for router access
- **Health Checks**: Container health monitoring
- **Logging**: Rotating logs with size limits

## Quick Start

### 1. Prepare the Environment

```bash
# Create config directory
mkdir -p config

# Ensure SSH keys are available (for router access)
# Make sure your SSH keys are in ~/.ssh/ or adjust the volume mount
```

### 2. Build and Run with Docker Compose

```bash
# Build and start the container
docker-compose up -d

# View logs
docker-compose logs -f

# Stop the container
docker-compose down
```

### 3. Manual Docker Build (Alternative)

```bash
# Build the image
docker build -t openwrt-parental-control .

# Run the container
docker run -d \
  --name openwrt-parental-control \
  --restart unless-stopped \
  --network host \
  -v $(pwd)/config:/app/config \
  -v ~/.ssh:/root/.ssh:ro \
  -e CONFIG_PATH=/app/config/config.json \
  -e TZ=Europe/London \
  openwrt-parental-control
```

## Configuration

### Environment Variables

- `CONFIG_PATH`: Path to config.json file (default: `/app/config/config.json`)
- `TZ`: Timezone for the container (default: `Europe/London`)

### Volume Mounts

- `./config:/app/config` - Persistent storage for configuration
- `~/.ssh:/root/.ssh:ro` - SSH keys for router access (read-only)

### First Run Setup

1. Start the container
2. The bot will create a default `config.json` in the `./config` directory
3. Edit `./config/config.json` with your:
   - Telegram bot token
   - Router SSH details (host, port, user)
   - Other preferences
4. Restart the container: `docker-compose restart`

## Monitoring

### View Logs
```bash
# Follow logs
docker-compose logs -f parental-control-bot

# View last 100 lines
docker-compose logs --tail 100 parental-control-bot
```

### Check Container Status
```bash
# Check if container is running
docker-compose ps

# Check container health
docker inspect openwrt-parental-control | grep -A 5 Health
```

### Manual Restart
```bash
# Restart the service
docker-compose restart parental-control-bot

# Or stop and start
docker-compose down
docker-compose up -d
```

## Troubleshooting

### Bot Won't Start
1. Check logs: `docker-compose logs parental-control-bot`
2. Verify config.json format is valid JSON
3. Ensure SSH keys have correct permissions
4. Check router connectivity from container

### SSH Connection Issues
```bash
# Test SSH connection from container
docker-compose exec parental-control-bot ssh -p 2222 root@your-router-ip

# Check SSH key permissions
ls -la ~/.ssh/
```

### Configuration Issues
```bash
# Edit config directly
nano ./config/config.json

# Validate JSON format
python -m json.tool ./config/config.json
```

## Auto-Restart Behavior

The container includes automatic restart logic:

- **Normal shutdown** (exit code 0): Container stops gracefully
- **Crash/error** (non-zero exit code): Container waits 5 seconds and restarts
- **Docker restart policy**: `unless-stopped` ensures container starts on boot
- **Health checks**: Monitors container health every 60 seconds

## Files Structure

```
openwrt-parentalcontrol/
├── Dockerfile              # Container definition
├── docker-compose.yml      # Orchestration config
├── requirements.txt        # Python dependencies
├── control_bot.py          # Main bot application
├── config/                 # Persistent configuration
│   └── config.json         # Bot configuration (auto-created)
└── README.md               # This file
```

## Security Notes

- SSH keys are mounted read-only for security
- Container runs with minimal privileges
- Network access is restricted to host network for router communication
- Sensitive configuration is stored in volumes, not in the image
