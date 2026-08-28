import sys
import time

# Import this first: user_data configures the CycloneDDS DLL search path on Windows.
from user_data import UserData
from unitree_sdk2py.core.channel import ChannelFactoryInitialize, ChannelPublisher


def main() -> None:
    # Optional argument: exact Windows network-interface name, e.g. "Ethernet".
    # If omitted, CycloneDDS lets the SDK auto-select an interface.
    network_interface = sys.argv[1] if len(sys.argv) > 1 else None
    ChannelFactoryInitialize(0, network_interface)

    pub = ChannelPublisher("topic", UserData)
    pub.Init()

    try:
        for _ in range(30):
            msg = UserData(
                string_data="Hello world",
                float_data=time.time(),
            )

            if pub.Write(msg, 0.5):
                print("Publish success. msg:", msg)
            else:
                print("Waiting for subscriber.")

            time.sleep(1.0)
    finally:
        pub.Close()


if __name__ == "__main__":
    main()
