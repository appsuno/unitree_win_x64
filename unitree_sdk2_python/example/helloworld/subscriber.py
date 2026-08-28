import sys

# Import this first: user_data configures the CycloneDDS DLL search path on Windows.
from user_data import UserData
from unitree_sdk2py.core.channel import ChannelFactoryInitialize, ChannelSubscriber


def main() -> None:
    # Optional argument: exact Windows network-interface name, e.g. "Ethernet".
    # If omitted, CycloneDDS lets the SDK auto-select an interface.
    network_interface = sys.argv[1] if len(sys.argv) > 1 else None
    ChannelFactoryInitialize(0, network_interface)

    sub = ChannelSubscriber("topic", UserData)
    sub.Init()

    print("Subscriber running. Press Ctrl+C to stop.")

    try:
        while True:
            msg = sub.Read(1.0)
            if msg is not None:
                print("Subscribe success. msg:", msg)
            else:
                print("Waiting for data...")
    except KeyboardInterrupt:
        print("Subscriber stopped.")
    finally:
        sub.Close()


if __name__ == "__main__":
    main()
