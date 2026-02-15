#!/bin/bash
# Shared functions for builder wrapper scripts.
# Source this file: source /usr/local/bin/builder-common.sh

# Detect worktrees directory based on environment
get_worktrees_dir() {
    # Production: /app/repos exists → /app/worktrees
    if [[ -d "/app/repos" ]]; then
        echo "/app/worktrees"
        return
    fi

    # Local development: check for strike repos
    if [[ -d "/Users/mradulsingh/strike/repos" ]]; then
        echo "/Users/mradulsingh/strike/worktrees"
        return
    fi

    # Fallback: try to detect from PWD if inside worktrees
    local pwd_worktrees
    pwd_worktrees=$(echo "$PWD" | grep -oE '^(.*/worktrees)' | head -1)
    if [[ -n "$pwd_worktrees" ]]; then
        echo "$pwd_worktrees"
        return
    fi

    # Default
    echo "/app/worktrees"
}

# Ensure a builder container exists and is running.
# Usage: ensure_container <container_name> <image> <cache_volume>
#
# Args:
#   container_name - Name for the container (e.g., zeus-builder)
#   image - Docker image name without prefix (e.g., zeus-builder)
#   cache_volume - Named volume for caching (e.g., maven-cache:/root/.m2/repository)
#                  Pass empty string for no cache volume.
ensure_container() {
    local name="$1"
    local image="$2"
    local cache_vol="$3"
    local worktrees_dir
    worktrees_dir=$(get_worktrees_dir)

    # Check if container is already running
    if ! docker ps --filter "name=$name" --filter "status=running" -q | grep -q .; then
        # Clean up stopped container if exists
        docker rm -f "$name" 2>/dev/null || true

        # Build cache volume argument
        local cache_arg=""
        if [[ -n "$cache_vol" ]]; then
            cache_arg="-v $cache_vol"
        fi

        # Spawn new container
        docker run -d --name "$name" \
            $cache_arg \
            -v "$worktrees_dir:$worktrees_dir" \
            --entrypoint sleep \
            "${IMAGE_PREFIX:-}$image" infinity >/dev/null
    fi

    # Update last-used timestamp for idle tracking
    docker exec "$name" sh -c 'date +%s > /tmp/.last-used' 2>/dev/null || true
}