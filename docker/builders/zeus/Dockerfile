# Zeus builder — Java 21 + Maven + Eclipse jdtls
FROM eclipse-temurin:21-jdk

ARG MAVEN_VERSION=3.9.9

RUN apt-get update && apt-get install -y --no-install-recommends git curl \
    && rm -rf /var/lib/apt/lists/*

# Install Maven
RUN curl -fsSL "https://dlcdn.apache.org/maven/maven-3/${MAVEN_VERSION}/binaries/apache-maven-${MAVEN_VERSION}-bin.tar.gz" \
    | tar -xz -C /opt \
    && ln -s "/opt/apache-maven-${MAVEN_VERSION}/bin/mvn" /usr/local/bin/mvn

# Install Eclipse jdtls (Java language server)
RUN mkdir -p /opt/jdtls && \
    curl -fsSL "https://download.eclipse.org/jdtls/milestones/1.43.0/jdt-language-server-1.43.0-202501231522.tar.gz" \
    | tar -xz -C /opt/jdtls

# Configure Maven settings with Buf + Confluent repositories
RUN --mount=type=secret,id=BUF_TOKEN \
    mkdir -p /root/.m2 && \
    BUF_TOKEN=$(cat /run/secrets/BUF_TOKEN) && \
    cat > /root/.m2/settings.xml <<EOF
<settings>
  <servers>
    <server>
      <id>buf</id>
      <configuration>
        <httpHeaders>
          <property>
            <name>Authorization</name>
            <value>Bearer ${BUF_TOKEN}</value>
          </property>
        </httpHeaders>
      </configuration>
    </server>
  </servers>
  <profiles>
    <profile>
      <id>default</id>
      <repositories>
        <repository>
          <id>buf</id>
          <url>https://buf.build/gen/maven</url>
          <releases><enabled>true</enabled></releases>
          <snapshots><enabled>false</enabled></snapshots>
        </repository>
        <repository>
          <id>confluent</id>
          <url>https://packages.confluent.io/maven/</url>
        </repository>
      </repositories>
      <pluginRepositories>
        <pluginRepository>
          <id>buf</id>
          <url>https://buf.build/gen/maven</url>
        </pluginRepository>
      </pluginRepositories>
    </profile>
  </profiles>
  <activeProfiles>
    <activeProfile>default</activeProfile>
  </activeProfiles>
</settings>
EOF

WORKDIR /work
