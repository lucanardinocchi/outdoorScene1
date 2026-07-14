"""Pure (ROS-free) extraction of MQTT-ready JSON from ROS 2 sensor messages.

This module is deliberately independent of ``rclpy`` / ``sensor_msgs`` so it can
be unit-tested offline against a recorded bag (e.g. with the ``rosbags``
library) as well as used live inside the ROS 2 bridge node. It only relies on
duck-typed attribute access that is common to both the native ROS message
classes and the ``rosbags`` deserialized objects.

The design goal is: **every field of every topic in the bag is represented in
the MQTT JSON**, flattened to top-level scalar keys wherever possible so that
Grafana's MQTT data source (which only expands top-level JSON keys) can chart
it. Fixed-size arrays (IMU covariances, camera K/D/R/P) are exploded into
indexed keys (``k_0`` ... ``k_8``); the large image and point-cloud payloads are
made accessible as a downscaled JPEG preview and a decoded, per-field point
sample respectively.
"""

from __future__ import annotations

import base64
import io

import numpy as np

try:  # Pillow is only needed for the JPEG image preview.
    from PIL import Image as PILImage

    _HAVE_PIL = True
except Exception:  # pragma: no cover - Pillow always present in the container
    _HAVE_PIL = False


# sensor_msgs/msg/PointField datatype enum -> numpy dtype string.
_PF_DTYPE = {
    1: "i1",  # INT8
    2: "u1",  # UINT8
    3: "i2",  # INT16
    4: "u2",  # UINT16
    5: "i4",  # INT32
    6: "u4",  # UINT32
    7: "f4",  # FLOAT32
    8: "f8",  # FLOAT64
}


def stamp_to_seconds(stamp) -> float:
    """builtin_interfaces/Time -> float seconds (epoch or bag-relative)."""
    return float(stamp.sec) + float(stamp.nanosec) * 1e-9


def snapshot_pointcloud(msg):
    """Copy the cloud byte buffer so worker threads can decode after the ROS
    callback returns and the live message may be reused."""
    class _Snap:
        pass

    snap = _Snap()
    snap.header = msg.header
    snap.height = int(msg.height)
    snap.width = int(msg.width)
    snap.point_step = int(msg.point_step)
    snap.row_step = int(msg.row_step)
    snap.is_dense = bool(msg.is_dense)
    snap.fields = msg.fields
    snap.data = bytes(msg.data)
    return snap


def snapshot_image(msg):
    """Copy image bytes for off-thread JPEG encoding."""
    class _Snap:
        pass

    snap = _Snap()
    snap.header = msg.header
    snap.height = int(msg.height)
    snap.width = int(msg.width)
    snap.encoding = msg.encoding
    snap.is_bigendian = int(msg.is_bigendian)
    snap.step = int(msg.step)
    snap.data = bytes(msg.data)
    return snap


def _as_list(arr):
    """Covariance / matrix fields may be numpy arrays or array('d'); listify."""
    try:
        return [float(v) for v in list(arr)]
    except TypeError:
        return []


def _explode(prefix, values, payload):
    """Add values as ``{prefix}_0 ... {prefix}_n`` scalar keys."""
    for i, v in enumerate(values):
        payload[f"{prefix}_{i}"] = v


def _attr(msg, *names):
    """Return the first attribute that exists. Native rclpy CameraInfo uses
    lowercase field names (``k``/``d``/``r``/``p``) while the ``rosbags``
    deserialized objects keep the ``.msg`` uppercase names; support both."""
    for n in names:
        if hasattr(msg, n):
            return getattr(msg, n)
    raise AttributeError(f"none of {names} on {type(msg).__name__}")


# --------------------------------------------------------------------------- #
# sensor_msgs/msg/Imu
# --------------------------------------------------------------------------- #
def imu_payload(msg) -> dict:
    """Full IMU: orientation quaternion, angular velocity, linear acceleration,
    and all three 3x3 covariance matrices."""
    o = msg.orientation
    av = msg.angular_velocity
    la = msg.linear_acceleration
    payload = {
        "stamp": stamp_to_seconds(msg.header.stamp),
        "frame_id": msg.header.frame_id,
        "orientation_x": float(o.x),
        "orientation_y": float(o.y),
        "orientation_z": float(o.z),
        "orientation_w": float(o.w),
        "angular_velocity_x": float(av.x),
        "angular_velocity_y": float(av.y),
        "angular_velocity_z": float(av.z),
        "linear_acceleration_x": float(la.x),
        "linear_acceleration_y": float(la.y),
        "linear_acceleration_z": float(la.z),
    }
    _explode("orientation_cov", _as_list(msg.orientation_covariance), payload)
    _explode("angular_velocity_cov", _as_list(msg.angular_velocity_covariance), payload)
    _explode("linear_acceleration_cov", _as_list(msg.linear_acceleration_covariance), payload)
    return payload


# --------------------------------------------------------------------------- #
# sensor_msgs/msg/CameraInfo
# --------------------------------------------------------------------------- #
def camera_info_payload(msg) -> dict:
    """Full camera intrinsics: dimensions, distortion model + D, K, R, P,
    binning and region of interest."""
    payload = {
        "stamp": stamp_to_seconds(msg.header.stamp),
        "frame_id": msg.header.frame_id,
        "height": int(msg.height),
        "width": int(msg.width),
        "distortion_model": msg.distortion_model,
        "binning_x": int(msg.binning_x),
        "binning_y": int(msg.binning_y),
        "roi_x_offset": int(msg.roi.x_offset),
        "roi_y_offset": int(msg.roi.y_offset),
        "roi_height": int(msg.roi.height),
        "roi_width": int(msg.roi.width),
        "roi_do_rectify": bool(msg.roi.do_rectify),
    }
    _explode("d", _as_list(_attr(msg, "d", "D")), payload)
    _explode("k", _as_list(_attr(msg, "k", "K")), payload)
    _explode("r", _as_list(_attr(msg, "r", "R")), payload)
    _explode("p", _as_list(_attr(msg, "p", "P")), payload)
    return payload


# --------------------------------------------------------------------------- #
# sensor_msgs/msg/Image
# --------------------------------------------------------------------------- #
def _image_to_rgb(msg) -> "np.ndarray | None":
    """Decode the raw image buffer into an HxWx3 uint8 RGB array for the given
    encoding. Returns None for encodings we do not know how to preview."""
    data = np.frombuffer(bytes(msg.data), dtype=np.uint8)
    h, w = int(msg.height), int(msg.width)
    enc = (msg.encoding or "").lower()
    try:
        if enc in ("bgra8", "rgba8"):
            img = data.reshape(h, w, 4)
            rgb = img[:, :, [2, 1, 0]] if enc == "bgra8" else img[:, :, [0, 1, 2]]
        elif enc in ("bgr8", "rgb8"):
            img = data.reshape(h, w, 3)
            rgb = img[:, :, ::-1] if enc == "bgr8" else img
        elif enc in ("mono8",):
            img = data.reshape(h, w)
            rgb = np.stack([img, img, img], axis=-1)
        else:
            return None
    except ValueError:
        return None
    return np.ascontiguousarray(rgb)


def image_payload(msg, jpeg_max_width: int = 640, jpeg_quality: int = 60) -> dict:
    """Image metadata plus a downscaled base64 JPEG data-URI preview so the
    actual camera frame is viewable in a Grafana panel (the full-resolution
    pixels remain losslessly in the rosbag)."""
    payload = {
        "stamp": stamp_to_seconds(msg.header.stamp),
        "frame_id": msg.header.frame_id,
        "height": int(msg.height),
        "width": int(msg.width),
        "encoding": msg.encoding,
        "is_bigendian": int(msg.is_bigendian),
        "step": int(msg.step),
        "data_bytes": int(len(msg.data)),
    }
    if _HAVE_PIL:
        rgb = _image_to_rgb(msg)
        if rgb is not None:
            pil = PILImage.fromarray(rgb, "RGB")
            if pil.width > jpeg_max_width:
                new_h = max(1, round(pil.height * jpeg_max_width / pil.width))
                pil = pil.resize((jpeg_max_width, new_h))
            buf = io.BytesIO()
            pil.save(buf, format="JPEG", quality=jpeg_quality)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            payload["jpeg"] = f"data:image/jpeg;base64,{b64}"
            payload["preview_width"] = pil.width
            payload["preview_height"] = pil.height
    return payload


# --------------------------------------------------------------------------- #
# tf2_msgs/msg/TFMessage
# --------------------------------------------------------------------------- #
def tf_transform_payloads(msg) -> list:
    """Return one flat payload per transform in the message (so each static
    transform can be published to its own MQTT topic and fully charted)."""
    out = []
    for t in msg.transforms:
        tr = t.transform.translation
        rot = t.transform.rotation
        out.append(
            {
                "stamp": stamp_to_seconds(t.header.stamp),
                "frame_id": t.header.frame_id,
                "child_frame_id": t.child_frame_id,
                "trans_x": float(tr.x),
                "trans_y": float(tr.y),
                "trans_z": float(tr.z),
                "rot_x": float(rot.x),
                "rot_y": float(rot.y),
                "rot_z": float(rot.z),
                "rot_w": float(rot.w),
            }
        )
    return out


# --------------------------------------------------------------------------- #
# sensor_msgs/msg/PointCloud2
# --------------------------------------------------------------------------- #
def _decode_pointcloud(msg) -> "np.ndarray":
    """Return a numpy structured array (one record per point) using the
    message's own field offsets and datatypes."""
    names, formats, offsets = [], [], []
    for f in msg.fields:
        if f.datatype not in _PF_DTYPE:
            continue
        names.append(f.name)
        formats.append(_PF_DTYPE[f.datatype])
        offsets.append(int(f.offset))
    dt = np.dtype(
        {
            "names": names,
            "formats": formats,
            "offsets": offsets,
            "itemsize": int(msg.point_step),
        }
    )
    n = int(msg.width) * int(msg.height)
    raw = np.frombuffer(bytes(msg.data), dtype=dt, count=n)
    return raw


def _field_stats(values) -> dict:
    v = np.asarray(values, dtype=np.float64)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return {"min": None, "max": None, "mean": None}
    return {
        "min": float(np.min(v)),
        "max": float(np.max(v)),
        "mean": float(np.mean(v)),
    }


def _pointcloud_valid(rec):
    """Decode once: structured array + valid-point mask."""
    xyz_ok = np.isfinite(rec["x"]) & np.isfinite(rec["y"]) & np.isfinite(rec["z"])
    return rec, xyz_ok


def pointcloud_meta_from_decoded(rec, xyz_ok, msg) -> dict:
    """Metadata + per-field stats from an already-decoded cloud."""
    field_names = [f.name for f in msg.fields]
    payload = {
        "stamp": stamp_to_seconds(msg.header.stamp),
        "frame_id": msg.header.frame_id,
        "height": int(msg.height),
        "width": int(msg.width),
        "point_count": int(rec.shape[0]),
        "valid_count": int(np.count_nonzero(xyz_ok)),
        "is_dense": bool(msg.is_dense),
        "point_step": int(msg.point_step),
        "row_step": int(msg.row_step),
        "num_fields": len(field_names),
        "fields": ",".join(field_names),
        "data_bytes": int(len(msg.data)),
    }
    for name in field_names:
        if name in rec.dtype.names:
            stats = _field_stats(rec[name])
            payload[f"{name}_min"] = stats["min"]
            payload[f"{name}_max"] = stats["max"]
            payload[f"{name}_mean"] = stats["mean"]
    return payload


def pointcloud_meta_payload(msg) -> dict:
    """Full point-cloud metadata plus per-field aggregate statistics."""
    rec = _decode_pointcloud(msg)
    _, xyz_ok = _pointcloud_valid(rec)
    return pointcloud_meta_from_decoded(rec, xyz_ok, msg)


# Order the per-point fields are packed into the binary frame. x/y/z come
# first (used as geometry); the rest are colour channels the viewer can select.
CLOUD_FIELD_ORDER = ["x", "y", "z", "intensity", "reflectivity", "ambient", "range", "ring", "t"]


def pointcloud_binary_from_decoded(rec, xyz_ok, msg, bridge_ms: int | None = None) -> bytes:
    """Binary cloud frame from an already-decoded structured array."""
    import json as _json

    available = [f for f in CLOUD_FIELD_ORDER if f in rec.dtype.names]
    available += [f for f in rec.dtype.names if f not in available]

    valid = rec[xyz_ok]
    n = int(valid.shape[0])

    columns = []
    bounds = {}
    for name in available:
        col = np.ascontiguousarray(valid[name].astype("<f4"))
        columns.append(col)
        if n:
            bounds[name] = [float(col.min()), float(col.max())]
        else:
            bounds[name] = [0.0, 0.0]

    header = {
        "type": "cloud",
        "stamp": stamp_to_seconds(msg.header.stamp),
        "frame_id": msg.header.frame_id,
        "n": n,
        "fields": available,
        "bounds": bounds,
        "width": int(msg.width),
        "height": int(msg.height),
        "total_points": int(rec.shape[0]),
    }
    if bridge_ms is not None:
        header["bridge_ms"] = bridge_ms
    header_bytes = _json.dumps(header).encode("utf-8")
    pad = (-(len(header_bytes) + 4)) % 4
    header_bytes += b" " * pad
    out = bytearray()
    out += np.uint32(len(header_bytes)).tobytes()
    out += header_bytes
    for col in columns:
        out += col.tobytes()
    return bytes(out)


def pointcloud_payloads(msg, bridge_ms: int | None = None) -> tuple[dict, bytes]:
    """Decode the cloud once and return (meta JSON dict, binary frame)."""
    rec = _decode_pointcloud(msg)
    _, xyz_ok = _pointcloud_valid(rec)
    meta = pointcloud_meta_from_decoded(rec, xyz_ok, msg)
    binary = pointcloud_binary_from_decoded(rec, xyz_ok, msg, bridge_ms=bridge_ms)
    return meta, binary


def pointcloud_binary_frame(msg) -> bytes:
    """Encode the **full-resolution** cloud as a browser-ready binary frame."""
    _, binary = pointcloud_payloads(msg)
    return binary
