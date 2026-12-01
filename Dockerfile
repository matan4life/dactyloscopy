# Three stages from one pinned base: an NBIS builder, a FingerJetFXOSE
# builder, and the runtime image. Only four files cross into the runtime.
# One base for all stages keeps the builders' glibc equal to the runtime's.
#
# The base is pinned by digest, not by tag, because a tag moves. Resolve a new
# digest with "docker buildx imagetools inspect".
FROM python:3.12-slim-bookworm@sha256:782412e85d0f0984994c290652577d4018aff08145c85b262bb63dc0c7522254 AS nbis-builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        cmake \
        curl \
        unzip \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src

# The publisher's archive, pinned by checksum. sha256sum -c stops the build on
# a mismatch, before anything is unpacked. The archive unpacks into Rel_5.0.0/.
ARG NBIS_URL=https://nigos.nist.gov/nist/nbis/nbis_v5_0_0.zip
ARG NBIS_SHA256=0adf8ab0f6b0e4208de50ca00ba21d3d77112ecd66288757ddfed21f6bee92c3
RUN curl -fsSL --retry 3 -o /tmp/nbis.zip "${NBIS_URL}" \
    && echo "${NBIS_SHA256}  /tmp/nbis.zip" | sha256sum -c - \
    && unzip -q /tmp/nbis.zip -d /tmp/nbis \
    && mv /tmp/nbis/Rel_5.0.0/* /src/ \
    && rm -rf /tmp/nbis.zip /tmp/nbis

# setup.sh refuses an install directory that does not exist.
RUN mkdir -p /usr/local/nbis \
    && ./setup.sh /usr/local/nbis --without-X11 --64

# GCC 10 defaults to -fno-common, and an2k/histogen then fails with a multiple
# definition of histo_head. setup.sh generates rules.mak, so patch line 142
# after it, and stop the build if the patch did not apply.
RUN sed -i '142s/-O2 -w -ansi/-O2 -w -ansi -fcommon/' rules.mak \
    && sed -n '142p' rules.mak \
    && sed -n '142p' rules.mak | grep -q -- '-fcommon'

# Build the whole tree: the packages share libraries, and a pruned build fails.
RUN make config && make it


# The FingerJetFXOSE builder. It compiles the library and the caller that this
# repository owns. Two files leave it: libFJFX.so and iso-extract.
FROM python:3.12-slim-bookworm@sha256:782412e85d0f0984994c290652577d4018aff08145c85b262bb63dc0c7522254 AS fjfx-builder

# git clones the source and the submodule. binutils, from build-essential,
# supplies readelf.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        cmake \
        git \
    && rm -rf /var/lib/apt/lists/*

# The project publishes no archive and no tag, so the pin is a commit id and
# its tree. The cxxtest submodule is pinned by commit too. Each check is a
# "test", so a mismatch stops the build.
ARG FJFX_REPO=https://github.com/FingerJetFXOSE/FingerJetFXOSE.git
ARG FJFX_COMMIT=1726ba08bf7f2137d2f861ac1ae124d5cd355eee
ARG FJFX_TREE=e523e7b7ad5ab6d6e8b0a6fd163696f13e4a8b48
ARG CXXTEST_COMMIT=a19f85fdf90f97e16d6e3e7e3d2d68c31cd89e3c

# Keep the clone path /w/src: builds at two paths give different bytes.
RUN git clone --no-checkout "${FJFX_REPO}" /w/src \
    && cd /w/src \
    && git checkout --detach "${FJFX_COMMIT}" \
    && test "$(git rev-parse HEAD)" = "${FJFX_COMMIT}" \
    && test "$(git rev-parse HEAD^{tree})" = "${FJFX_TREE}" \
    && git submodule update --init --recursive \
    && test "$(git -C cxxtest rev-parse HEAD)" = "${CXXTEST_COMMIT}"

# cmake runs directly, not through runCMake.sh, so that FRFXLL_BUILD is fixed
# at 0. Otherwise version.cmake sets it from the commit count of the clone.
WORKDIR /w/src/FingerJetFXOSE/build/Linux-x86_64/x64
RUN cmake -G "Unix Makefiles" -D32BITS=OFF -D64BITS=ON -DFRFXLL_BUILD=0 \
        /w/src/FingerJetFXOSE \
    && make -j1

# The upstream suites are a gate: a failed test stops the build.
WORKDIR /w/src/FingerJetFXOSE/dist/Linux-x86_64/x64
RUN ./testFRFXLL && ./testFRFXLLInternals

# The caller. It links libFJFX.so by name, with no RPATH or RUNPATH; readelf
# checks both. It is the only path that .dockerignore admits.
COPY implementation/tools/iso-extract.c /w/iso-extract.c
RUN gcc -std=c99 -O2 -Wall -Wextra -pedantic \
        -I /w/src/FingerJetFXOSE/libFJFX/include \
        -o /w/iso-extract /w/iso-extract.c \
        -L /w/src/FingerJetFXOSE/dist/Linux-x86_64/x64 -lFJFX \
    && readelf -d /w/src/FingerJetFXOSE/dist/Linux-x86_64/x64/libFJFX.so \
        | grep -E 'SONAME' \
    && readelf -d /w/iso-extract | grep -E 'NEEDED|RPATH|RUNPATH' \
    && readelf -d /w/iso-extract | grep -q 'NEEDED.*\[libFJFX\.so\]' \
    && ! readelf -d /w/iso-extract | grep -qE 'RPATH|RUNPATH'


FROM python:3.12-slim-bookworm@sha256:782412e85d0f0984994c290652577d4018aff08145c85b262bb63dc0c7522254

# Exact versions, and only these. Pillow converts the TIFF images to the PNG
# that mindtct reads and the PGM that iso-extract reads.
RUN pip install --no-cache-dir \
        numpy==2.5.2 \
        pytest==9.1.1 \
        pillow==12.3.0

# mindtct and bozorth3 link only libm and libc; libpng and zlib are static.
# scripts/check_tools.sh checks the links and the digests.
COPY --from=nbis-builder /src/mindtct/bin/mindtct /usr/local/bin/mindtct
COPY --from=nbis-builder /src/bozorth3/bin/bozorth3 /usr/local/bin/bozorth3

# The library and the caller. ldconfig puts /usr/local/lib in the loader cache.
COPY --from=fjfx-builder /w/src/FingerJetFXOSE/dist/Linux-x86_64/x64/libFJFX.so /usr/local/lib/libFJFX.so
COPY --from=fjfx-builder /w/iso-extract /usr/local/bin/iso-extract
RUN ldconfig

WORKDIR /work

# /work is a bind mount of the tree, not a copy: git pins the code, the image
# pins the environment.
ENV PYTHONPATH=/work

# No .pyc files in the bind mount.
ENV PYTHONDONTWRITEBYTECODE=1
