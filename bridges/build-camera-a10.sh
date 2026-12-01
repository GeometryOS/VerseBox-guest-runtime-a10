#!/bin/sh
# A10 的相机组：客体侧的 HAL1 模块与 provider@2.4。
#
#   sh runtime/build-media-tools.sh      相机包的 HIDL 头由这一步生成，与媒体共用一份 hidl-gen
#   sh bridges/build-camera-a10.sh
#
# 产物（bridges/camera/lib 与 bridges/camera/bin）：
#   camera.a10vm.so   ro.hardware.camera=a10vm 时 hw_get_module 加载的 HAL1 模块
#   camera-provider   provider@2.4 的 legacy/0 实例，把 HAL1 包成 device@1.0/legacy/N
#   cameraserver      客体侧的相机服务进程，服务体用镜像里的 libcameraservice.so
#
# 镜像里既没有相机 HAL 也没有 provider 服务，这两件只能由本仓库产出。镜像那份
# /system/bin/cameraserver 是 32 位 ARM（ELF32），客体是纯 arm64，exec 它只会得到
# "is 32-bit instead of 64-bit"，所以服务进程也要自己编。链接闭包取两处：媒体组已经
# 抽好的镜像库在 runtime/build/media/lib，相机自己的 HIDL 库按 rootfs 里的路径取。
set -eu
: "${MODULE:=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)}"
. "$(dirname -- "$0")/compile.sh"
set +u
. "$MODULE/vendor/binder/compile.sh"

NATIVE="$MODULE/vendor/native"
UP="$RT/upstream"
AV="$UP/frameworks/av"
HW="$UP/hardware/interfaces/camera"
SYSMI="$UP/system/media"
LIBHIDL="$UP/system/libhidl"
GEN="$MODULE/runtime/build/media/generated/include"
AIDLGEN="$MODULE/runtime/build/media/generated/aidl"
DEPS="$MODULE/runtime/build/media/lib"
CAMERALIB="$MODULE/rootfs/system/lib64"
GOUT="$OUT/camera"
GOBJ="$GOUT/obj"
mkdir -p "$GOUT/lib" "$GOUT/bin" "$GOBJ"

for required in "$NATIVE/HostCameraHal.cpp" "$NATIVE/HostCameraFrames.cpp" \
                 "$NATIVE/HostCameraProvider.cpp" \
                 "$GEN/android/hardware/camera/provider/2.4/ICameraProvider.h" \
                 "$HW/device/1.0/default/CameraDevice.cpp" \
                 "$AV/camera/cameraserver/main_cameraserver.cpp" \
                 "$HW/common/1.0/default/CameraModule.cpp" \
                 "$LIBHIDL/transport/allocator/1.0/default/AshmemAllocator.cpp" \
                 "$DEPS/libhardware.so" \
                 "$CAMERALIB/android.hardware.camera.provider@2.4.so" \
                 "$CAMERALIB/android.hardware.camera.device@1.0.so" \
                 "$CAMERALIB/android.hardware.camera.common@1.0.so" \
                 "$CAMERALIB/libcameraservice.so" ; do
    if [ ! -f "$required" ]; then
        printf 'camera: 缺 %s\n' "$required" >&2
        printf 'camera: HIDL 头靠 sh runtime/build-media-tools.sh，源码靠 python runtime/fetch-a10-sources.py\n' >&2
        exit 1
    fi
done

crt_so
crt_pie

# 相机自己的 HIDL 库不在媒体那份清单里，按镜像路径取，并只取 provider 真正要的那几件。
camera_libraries() {
    for path in "$DEPS"/*.so "$CAMERALIB"/android.hardware.camera.provider@2.4.so \
                "$CAMERALIB"/android.hardware.camera.device@1.0.so \
                "$CAMERALIB"/android.hardware.camera.common@1.0.so \
                "$CAMERALIB"/libcameraservice.so ; do
        [ -f "$path" ] && printf '%s\n' "$path"
    done
}

# 与 build-media.sh 的 camera_compile 同一套参数：不开 VNDK，因为相机服务要读系统侧的头。
camera_compile() {
    input=$1
    object=$2
    shift 2
    compile "$input" "$object" -std=gnu++17 -fno-exceptions -fno-rtti -fno-sized-deallocation \
        -DA10VM_PRIVATE_RUNTIME -D_FILE_OFFSET_BITS=64 -DLOG_NDEBUG=1 \
        -DLIBLOG_LOG_TAG=1006 -DSNET_EVENT_LOG_TAG=1397638484 -Wno-deprecated-declarations \
        -I"$UP/system/core/base/include" -I"$UP/system/core/liblog/include" \
        -I"$UP/system/core/libcutils/include" -I"$UP/system/core/libutils/include" \
        -I"$UP/system/core/libsystem/include" -I"$UP/system/core/include" \
        -I"$UP/system/core/libsync/include" \
        -I"$UP/frameworks/native/libs/binder/include" -I"$UP/system/libhwbinder/include" \
        -I"$UP/frameworks/native/libs/binderthreadstate/include" \
        -I"$GEN" -I"$AIDLGEN" \
        -I"$HW/common/1.0/default/include" -I"$HW/device/1.0/default" \
        -I"$LIBHIDL/base/include" -I"$LIBHIDL/transport/include" \
        -I"$LIBHIDL/libhidlmemory/include" -I"$LIBHIDL/transport/token/1.0/utils/include" \
        -I"$LIBHIDL/transport/memory/1.0/default" \
        -I"$LIBHIDL/transport/allocator/1.0/default" \
        -I"$UP/system/libfmq/include" \
        -I"$SYSMI/camera/include" -I"$SYSMI/private/camera/include" \
        -I"$UP/frameworks/native/headers/media_plugin" \
        -I"$UP/frameworks/native/headers/media_plugin/media/openmax" \
        -I"$UP/frameworks/native/libs/nativebase/include" \
        -I"$UP/frameworks/native/libs/gui/include" -I"$UP/frameworks/native/libs/ui/include" \
        -I"$UP/frameworks/native/libs/nativewindow/include" \
        -I"$UP/frameworks/native/opengl/include" \
        -I"$UP/frameworks/native/libs/arect/include" -I"$UP/frameworks/native/libs/math/include" \
        -I"$UP/frameworks/av/camera/include" -I"$UP/frameworks/av/camera/include/camera" \
        -I"$UP/frameworks/av/media/libmedia/include" \
        -I"$UP/hardware/libhardware/include" "$@"
}

# HAL1 模块：只依赖 hardware/camera.h 与宿主传输，帧通路另外编一份。
# 传输照旧域的做法编进本库，不链 liba10vm-guest-devices：HAL 要被 dlopen 进 provider 进程，
# 那台进程不一定已经带上了设备组的库。
objects=
for source in "$NATIVE/HostCameraHal.cpp" "$NATIVE/HostCameraFrames.cpp" \
              "$NATIVE/HostDeviceTransport.cpp" ; do
    object="$GOBJ/$(basename "$source" .cpp).o"
    camera_compile "$source" "$object" -I"$NATIVE"
    objects="$objects $object"
done
ld.lld -shared -soname camera.a10vm.so -z now -z relro -z max-page-size=4096 \
    --hash-style=gnu --eh-frame-hdr --build-id=sha1 --no-undefined --as-needed \
    "$OUT/obj/crt/crtbegin_so.o" $objects "$DEPS/libhardware.so" \
    "$LIBCXX" "$LIBUNWIND" "$LIBM" "$LIBDL" "$LIBC" \
    "$BUILTINS" "$OUT/obj/crt/crtend_so.o" -o "$GOUT/lib/camera.a10vm.so"

# provider：HAL1 包成 device@1.0，再把 provider@2.4 的 legacy/0 注册给 servicemanager。
# CameraDevice 与 CameraModule 是 AOSP 10 的默认实现，原样编进本二进制，不引客体那份。
objects=
for source in "$NATIVE/HostCameraProvider.cpp" \
              "$HW/device/1.0/default/CameraDevice.cpp" \
              "$HW/common/1.0/default/CameraModule.cpp" \
              "$HW/common/1.0/default/CameraMetadata.cpp" \
              "$HW/common/1.0/default/HandleImporter.cpp" \
              "$LIBHIDL/transport/allocator/1.0/default/AshmemAllocator.cpp" ; do
    object="$GOBJ/provider-$(basename "$source" .cpp).o"
    camera_compile "$source" "$object" -I"$HW/common/1.0/default"
    objects="$objects $object"
done
ld.lld -pie -e _start -dynamic-linker /system/bin/linker64 -z now -z relro -z max-page-size=4096 \
    --hash-style=gnu --eh-frame-hdr --build-id=sha1 --no-undefined --as-needed \
    "$OUT/obj/crt/crtbegin.o" $objects $(camera_libraries) \
    "$LIBCXX" "$LIBUNWIND" "$LIBM" "$LIBDL" "$LIBC" \
    "$LINKER" "$BUILTINS" "$OUT/obj/crt/crtend.o" -o "$GOUT/bin/camera-provider"

# cameraserver：镜像那份 /system/bin/cameraserver 是 32 位 ARM，客体是纯 arm64，
# exec 它只会得到 "is 32-bit instead of 64-bit"；服务体仍用镜像的 libcameraservice.so。
camera_compile "$AV/camera/cameraserver/main_cameraserver.cpp" "$GOBJ/cameraserver.o" \
    -I"$AV/services/camera/libcameraservice"
ld.lld -pie -e _start -dynamic-linker /system/bin/linker64 -z now -z relro -z max-page-size=4096 \
    --hash-style=gnu --eh-frame-hdr --build-id=sha1 --no-undefined --as-needed \
    "$OUT/obj/crt/crtbegin.o" "$GOBJ/cameraserver.o" $(camera_libraries) \
    "$LIBCXX" "$LIBUNWIND" "$LIBM" "$LIBDL" "$LIBC" \
    "$LINKER" "$BUILTINS" "$OUT/obj/crt/crtend.o" -o "$GOUT/bin/cameraserver"

# 三件都只许依赖运行时闭包与镜像里已有的库：相机组不产出第三方 .so，
# 任何一条 NEEDED 落在这两处之外，说明链接进了别处的东西。
for f in "$GOUT/lib/camera.a10vm.so" "$GOUT/bin/camera-provider" "$GOUT/bin/cameraserver"; do
    llvm-readelf -hlWd "$f" > "$f.elf.txt"
    llvm-nm -u "$f" > "$f.undefined.txt"
    for needed in $(llvm-readelf -d "$f" | sed -n 's/.*Shared library: \[\(.*\)\].*/\1/p'); do
        case "$needed" in
            libc.so|libdl.so|libm.so|libunwind.so) continue ;;
        esac
        if [ ! -f "$CAMERALIB/$needed" ]; then
            printf 'camera: %s 的 NEEDED 里出现 %s，镜像与运行时闭包里都没有\n' \
                "$(basename "$f")" "$needed" >&2
            exit 1
        fi
    done
done

printf 'camera finished\n'
for f in "$GOUT/lib/camera.a10vm.so" "$GOUT/bin/camera-provider" "$GOUT/bin/cameraserver"; do
    printf '  %s  %s  %s\n' "$(wc -c < "$f" | tr -d ' ')" \
        "$(sha256sum -t "$f" | cut -d ' ' -f 1)" "$(basename "$f")"
done
