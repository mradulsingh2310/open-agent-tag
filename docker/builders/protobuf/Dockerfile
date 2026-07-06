# Protobuf builder: Buf CLI
FROM bufbuild/buf:latest AS buf

FROM alpine:3.20

RUN apk add --no-cache git

COPY --from=buf /usr/local/bin/buf /usr/local/bin/buf

# Configure .netrc for Buf registry auth
RUN --mount=type=secret,id=BUF_TOKEN \
    BUF_TOKEN=$(cat /run/secrets/BUF_TOKEN) && \
    cat > /root/.netrc <<EOF
machine buf.build
    login _token
    password ${BUF_TOKEN}
EOF
RUN \
    chmod 600 /root/.netrc

WORKDIR /work
