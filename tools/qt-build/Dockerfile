# Build environment of the UniTotem Qt 6.12 packages (Debian trixie, the release of the images). Cross compiles arm64 with Debian
# multiarch (crossbuild-essential-arm64 and :arm64 development libraries), as Debian does for cross builds.
FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils \
    build-essential cmake ninja-build pkg-config git perl python3 python3-venv python3-html5lib python3-setuptools \
    nodejs gperf bison flex clang llvm lld libclang-dev llvm-dev unzip rsync dpkg-dev fakeroot file patchelf && rm -rf /var/lib/apt/lists/*
# development libraries for the host architecture; the same list with :arm64 is installed by Dockerfile.arm64 (cross)
COPY deps.txt /deps.txt
RUN apt-get update && apt-get install -y --no-install-recommends $(grep -v '^#' /deps.txt | tr '\n' ' ') && rm -rf /var/lib/apt/lists/*
