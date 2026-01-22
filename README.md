# Ceph NVMe-oF gRPC Cinder Volume Driver

A Cinder volume driver that exposes RBD images over NVMe-oF using the Ceph NVMe-oF Gateway gRPC API.

## Overview

This driver extends OpenStack Cinder's built-in RBDDriver to provide NVMe-oF (NVMe over Fabrics) access to Ceph RBD volumes. It manages the full lifecycle of volumes using RBD while exposing them to compute nodes via NVMe/TCP through the Ceph NVMe-oF Gateway.

**Key Features:**
- Leverages existing RBD infrastructure for volume lifecycle (create, clone, delete, extend)
- Exposes volumes over NVMe/TCP or NVMe/RDMA for high-performance block access
- Automatic subsystem, namespace, and listener management via gRPC
- Host-based access control with NQN-based ACLs
- Optional DH-CHAP authentication support
- High availability support via the Ceph NVMe-oF Gateway

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         OpenStack Cinder                            │
│  ┌───────────────────────────────────────────────────────────────┐  │
│  │              CephNvmeofGrpcRBDDriver                          │  │
│  │  ┌─────────────────────┐   ┌────────────────────────────────┐ │  │
│  │  │  RBDDriver (parent) │   │     NvmeofGrpcClient           │ │  │
│  │  │  - create_volume    │   │     - create_subsystem         │ │  │
│  │  │  - delete_volume    │   │     - namespace_add            │ │  │
│  │  │  - extend_volume    │   │     - create_listener          │ │  │
│  │  │  - clone_volume     │   │     - add_host                 │ │  │
│  │  └─────────────────────┘   └────────────────────────────────┘ │  │
│  └───────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────┬──────────────────────────────────┘
                                   │ gRPC
                                   ▼
┌─────────────────────────────────────────────────────────────────────┐
│                     Ceph NVMe-oF Gateway                            │
│  ┌─────────────────┐  ┌──────────────────┐  ┌────────────────────┐  │
│  │   Subsystems    │  │   Namespaces     │  │    Listeners       │  │
│  │   (NQN-based)   │  │   (RBD images)   │  │   (TCP/RDMA)       │  │
│  └─────────────────┘  └──────────────────┘  └────────────────────┘  │
└──────────────────────────────────┬──────────────────────────────────┘
                                   │ NVMe/TCP
                                   ▼
┌─────────────────────────────────────────────────────────────────────┐
│                      Compute Node (Nova)                            │
│                  os-brick NVMe-oF connector                         │
└─────────────────────────────────────────────────────────────────────┘
```

## File Structure

```
cinder/volume/drivers/nvmeof/
├── __init__.py
├── ceph_nvmeof_grpc_rbd.py    # Main Cinder driver
├── grpc_client.py             # gRPC client wrapper
├── gateway_pb2.py             # Generated protobuf messages
└── gateway_pb2_grpc.py        # Generated gRPC service stubs
```

## Installation

1. Copy the driver files to your Cinder installation:
   ```bash
   cp -r nvmeof /opt/stack/cinder/cinder/volume/drivers/
   ```

2. Ensure the required dependencies are installed:
   ```bash
   pip install grpcio grpcio-tools
   ```

3. Restart the Cinder volume service:
   ```bash
   systemctl restart cinder-volume
   ```

## Configuration

Add the following to your `cinder.conf`:

### Basic Configuration

```ini
[nvmeof-rbd]
# Driver class
volume_driver = cinder.volume.drivers.nvmeof.ceph_nvmeof_grpc_rbd.CephNvmeofGrpcRBDDriver
volume_backend_name = nvmeof-rbd

# RBD settings (inherited from RBDDriver)
rbd_pool = volumes
rbd_user = cinder
rbd_ceph_conf = /etc/ceph/ceph.conf
rbd_keyring_conf = /etc/ceph/ceph.client.cinder.keyring

# NVMe-oF Gateway settings
gw_address = 192.168.1.100:5500
transport_addr = 192.168.1.100
transport_port = 4420
transport = tcp
addr_family = ipv4
```

### Full Configuration Reference

```ini
[nvmeof-rbd]
# === Driver Class ===
volume_driver = cinder.volume.drivers.nvmeof.ceph_nvmeof_grpc_rbd.CephNvmeofGrpcRBDDriver
volume_backend_name = nvmeof-rbd

# === RBD Settings (from parent RBDDriver) ===
rbd_pool = volumes
rbd_user = cinder
rbd_ceph_conf = /etc/ceph/ceph.conf
rbd_keyring_conf = /etc/ceph/ceph.client.cinder.keyring

# === Gateway Connection ===
# gRPC endpoint (required)
gw_address = 192.168.1.100:5500

# mTLS settings (optional)
gw_mtls = false
gw_client_cert = /etc/cinder/nvmeof/client.crt
gw_client_key = /etc/cinder/nvmeof/client.key
gw_ca_cert = /etc/cinder/nvmeof/ca.crt

# === NVMe-oF Transport ===
# Transport address visible to compute nodes (required)
transport_addr = 192.168.1.100
transport_port = 4420
transport = tcp
addr_family = ipv4

# === Subsystem Configuration ===
# Use a fixed NQN (optional - defaults to per-project NQN)
# subsystem_nqn = nqn.2014-08.org.openstack:cinder

# Create a separate subsystem per volume (lab/debug only)
subsystem_per_volume = false

# Maximum namespaces per subsystem
max_namespaces = 1024

# Enable high availability
enable_ha = false

# Don't append group suffix to NQN
no_group_append = false

# === Authentication ===
# DH-CHAP key for subsystem authentication
# dhchap_key = <your-key>
# key_encrypted = false

# === Host ACL ===
# Automatically add Nova connector host NQN to subsystem
acl_add_connector_host = true

# Additional static host NQNs to permit
# acl_static_hosts = nqn.2014-08.org.nvmexpress:uuid:xxx,nqn.2014-08.org.nvmexpress:uuid:yyy

# === Namespace Options ===
# Block size for namespaces
block_size = 512

# Create RBD image if it doesn't exist (normally false - RBD driver creates images)
create_image = false

# Disable auto-visibility for namespaces
no_auto_visible = false

# Force namespace addition even if RBD image is already used elsewhere
force_namespace_add = false

# === Listener Management ===
# Ensure listener exists when attaching volumes
ensure_listener = true

# Update listener configuration during attach
update_listener_on_attach = true

# Delete listener when no namespaces remain (not recommended for production)
delete_listener_on_last_detach = false

# === Subsystem Cleanup ===
# Delete subsystem on last detach (only for subsystem_per_volume mode)
delete_subsystem_on_last_detach = false
```

### Enable the Backend

```ini
[DEFAULT]
enabled_backends = nvmeof-rbd
```

## How It Works

### Volume Creation
1. User creates a Cinder volume
2. The driver calls the parent RBDDriver to create the RBD image
3. The RBD image is stored in the configured Ceph pool

### Volume Attachment (initialize_connection)
1. Driver creates/ensures an NVMe subsystem exists (per-project or per-volume)
2. Driver adds the compute node's host NQN to the subsystem ACL
3. Driver creates/ensures a listener on the gateway
4. Driver adds a namespace mapping the RBD image to the subsystem
5. Returns NVMe-oF connection info to os-brick on the compute node

### Volume Detachment (terminate_connection)
1. Driver removes the namespace from the subsystem
2. Driver removes the host NQN from the ACL
3. Optionally cleans up listener and subsystem if empty

### Volume Deletion
1. Driver performs best-effort cleanup of any remaining namespaces
2. Parent RBDDriver deletes the RBD image

## Subsystem Naming Strategies

The driver supports three subsystem naming strategies:

| Strategy | Configuration | NQN Pattern | Use Case |
|----------|---------------|-------------|----------|
| Per-Project | (default) | `nqn.2014-08.org.openstack:proj:<project_id>` | Production - volumes grouped by project |
| Fixed | `subsystem_nqn = <nqn>` | `<configured_nqn>` | All volumes in one subsystem |
| Per-Volume | `subsystem_per_volume = true` | `nqn.2014-08.org.openstack:vol:<volume_id>` | Lab/debug only |

## Compute Node Requirements

Compute nodes must have:

1. **NVMe-CLI tools** installed:
   ```bash
   apt install nvme-cli    # Debian/Ubuntu
   yum install nvme-cli    # RHEL/CentOS
   ```

2. **os-brick** with NVMe-oF connector support

3. **Host NQN** configured (usually auto-generated):
   ```bash
   cat /etc/nvme/hostnqn
   # If not present, generate one:
   nvme gen-hostnqn > /etc/nvme/hostnqn
   ```

4. **Network connectivity** to the NVMe-oF gateway on the transport port (default: 4420/tcp)

## Troubleshooting

### Check Gateway Connectivity
```bash
# Test gRPC connectivity (from cinder-volume node)
grpcurl -plaintext 192.168.1.100:5500 list
```

### Verify Subsystems and Namespaces
```bash
# Using nvme-cli on the gateway or admin node
nvme nvme-of subsystem list
nvme nvme-of namespace list -n <nqn>
```

### Check Cinder Logs
```bash
tail -f /var/log/cinder/cinder-volume.log | grep -i nvme
```

### Common Issues

| Issue | Cause | Solution |
|-------|-------|----------|
| Gateway connection failed | gRPC endpoint unreachable | Check firewall, verify gw_address |
| Namespace already exists | Volume previously attached | Set `force_namespace_add = true` or clean up manually |
| Host NQN not found | Connector missing NQN | Ensure hostnqn file exists on compute node |
| Listener creation failed | Port already in use | Check for conflicting services on transport_port |

## Security Considerations

1. **mTLS**: Enable `gw_mtls` for encrypted gRPC communication in production
2. **DH-CHAP**: Configure `dhchap_key` for NVMe-oF authentication
3. **Host ACLs**: The driver automatically manages host NQN access; avoid setting overly permissive ACLs
4. **Network Isolation**: Consider using dedicated storage networks for NVMe/TCP traffic

## API Reference

### NvmeofGrpcClient Methods

| Category | Method | Description |
|----------|--------|-------------|
| **Subsystem** | `create_subsystem()` | Create NVMe subsystem |
| | `delete_subsystem()` | Delete subsystem |
| | `list_subsystems()` | List all subsystems |
| **Namespace** | `namespace_add()` | Map RBD image to namespace |
| | `namespace_delete()` | Remove namespace |
| | `namespace_resize()` | Resize namespace |
| | `list_namespaces()` | List namespaces in subsystem |
| | `namespace_set_qos_limits()` | Configure QoS for namespace |
| **Listener** | `create_listener()` | Create transport listener |
| | `delete_listener()` | Remove listener |
| | `list_listeners()` | List listeners |
| **Host** | `add_host()` | Add host to subsystem ACL |
| | `remove_host()` | Remove host from ACL |
| | `list_hosts()` | List permitted hosts |
| **Gateway** | `get_gateway_info()` | Get gateway version/status |
| | `get_gateway_stats()` | Get gateway statistics |

## Version History

| Version | Changes |
|---------|---------|
| 2.0.0 | Current version - full gRPC client implementation, enhanced listener management |

## References

- [Ceph NVMe-oF Gateway Documentation](https://docs.ceph.com/en/latest/rbd/nvmeof/)
- [OpenStack Cinder RBD Driver](https://docs.openstack.org/cinder/latest/configuration/block-storage/drivers/ceph-rbd-volume-driver.html)
- [NVMe over Fabrics Specification](https://nvmexpress.org/specifications/)