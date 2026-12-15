# Use an official SBCL image as the base
FROM ubuntu:latest

# Set the working directory
WORKDIR /usr/src/app
ARG TARGETARCH

# Install dependencies
RUN apt-get update && \
    apt-get install -y \
    build-essential \
    wget 

RUN apt-get install -y \
    openssl \
    libssl-dev \
    libtool \
    autoconf \
    unzip 

RUN case "$TARGETARCH" in \
      amd64) cmake_arch=x86_64 ;; \
      arm64) cmake_arch=aarch64 ;; \
      *) echo "Unsupported Docker target architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac && \
    wget -q "https://github.com/Kitware/CMake/releases/download/v3.31.4/cmake-3.31.4-linux-${cmake_arch}.tar.gz" -O /tmp/cmake.tar.gz && \
    tar -xzf /tmp/cmake.tar.gz --strip-components=1 -C /usr/local && \
    rm /tmp/cmake.tar.gz

#Install git
RUN apt-get install -y git
RUN apt-get install -y xorg-dev
RUN apt-get install -y g++

RUN apt-get update && \
    apt-get install -y \
    build-essential \
    wget 


RUN git clone --branch v3.1.1 --depth 1 https://github.com/erincatto/box2d.git
# RUN git clone https://github.com/erincatto/box2d.git
# HOTFIX 1: Fix the CMakeLists.txt file to not build the samples
RUN sed -i 's/option(BOX2D_SAMPLES "Build the Box2D samples" ON)/option(BOX2D_SAMPLES "Build the Box2D samples" OFF)/g' /usr/src/app/box2d/CMakeLists.txt
RUN cd  /usr/src/app/box2d && \
    ./build.sh


RUN apt install -y sbcl clang
    
COPY gameserver/ /usr/src/app/gameserver/
RUN cd /usr/src/app/gameserver && \
    clang -I ../box2d/include -g -pedantic -Wall -fPIC -shared -Wl,--no-undefined -lm -o wrapper.so wrapper.c ../box2d/build/src/libbox2d.a

EXPOSE 8000
EXPOSE 45678
EXPOSE 8001

ENV GEOMATES_BIND_ALL=1

WORKDIR /usr/src/app/gameserver

CMD ["sbcl", "--script", "geomates.lisp"]