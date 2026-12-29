# Guest integration for running the image in a VM. Every service is gated on
# its hypervisor, so none runs on bare metal.
kind: stack

depends:
  - cosmic-deps/qemu-guest-agent.bst
  - cosmic-deps/hyperv-daemons.bst

(?):
- arch == "x86_64":
    depends:
      (>):
      - cosmic-deps/open-vm-tools.bst
