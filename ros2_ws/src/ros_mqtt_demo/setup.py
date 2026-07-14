from glob import glob
from setuptools import find_packages, setup

package_name = "ros_mqtt_demo"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", [f"resource/{package_name}"]),
        (f"share/{package_name}", ["package.xml"]),
        (f"share/{package_name}/launch", glob("launch/*.launch.py")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Student",
    maintainer_email="student@example.com",
    description="ROS 2 -> MQTT bridge for the outdoorScene1 Ouster + RGB bag.",
    license="MIT",
    entry_points={
        "console_scripts": [
            "mqtt_telemetry_bridge = ros_mqtt_demo.mqtt_telemetry_bridge:main",
        ],
    },
)
