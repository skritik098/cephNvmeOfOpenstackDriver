# /opt/stack/cinder/cinder/volume/drivers/nvmeof/grpc_client.py
import grpc
from typing import Optional, Dict, Any

from . import gateway_pb2 as gw
from . import gateway_pb2_grpc as gw_grpc

class NvmeofGrpcClient:
    """
    Thin, Cinder-friendly client for the Ceph NVMe-oF Gateway gRPC API.
    Updated to match the actual gateway.proto file from the Ceph NVMe-oF repository.
    """

    def __init__(
        self,
        server_address: str,           # "gw.example.com:5500"
        mtls: bool = False,
        client_cert: Optional[str] = None,
        client_key: Optional[str] = None,
        ca_cert: Optional[str] = None,
        channel_options: Optional[Dict[str, Any]] = None,
        timeout: float = 30.0,
    ):
        self.server_address = server_address
        self.timeout = timeout

        opts = []
        if channel_options:
            for k, v in channel_options.items():
                opts.append((k, v))

        if mtls:
            if not (client_cert and client_key and ca_cert):
                raise ValueError("mTLS selected but client_cert/client_key/ca_cert not provided")

            with open(client_cert, "rb") as f:
                cert_chain = f.read()
            with open(client_key, "rb") as f:
                private_key = f.read()
            with open(ca_cert, "rb") as f:
                root_certs = f.read()

            creds = grpc.ssl_channel_credentials(root_certificates=root_certs,
                                                 private_key=private_key,
                                                 certificate_chain=cert_chain)
            self.channel = grpc.secure_channel(server_address, creds, options=opts)
        else:
            self.channel = grpc.insecure_channel(server_address, options=opts)

        self.stub = gw_grpc.GatewayStub(self.channel)

    def close(self):
        """Close the gRPC channel."""
        if hasattr(self, 'channel'):
            self.channel.close()

    # ---------- Subsystem Management ----------

    def create_subsystem(self, nqn: str, serial_number: str,
                         max_namespaces: int = 1024,
                         enable_ha: bool = True,
                         no_group_append: Optional[bool] = None,
                         dhchap_key: Optional[str] = None,
                         key_encrypted: bool = False):
        """Create a subsystem."""
        req = gw.create_subsystem_req(
            subsystem_nqn=nqn,
            serial_number=serial_number,
            enable_ha=enable_ha
        )
        if max_namespaces is not None:
            req.max_namespaces = max_namespaces
        if no_group_append is not None:
            req.no_group_append = no_group_append
        if dhchap_key is not None:
            req.dhchap_key = dhchap_key
            req.key_encrypted = key_encrypted

        return self.stub.create_subsystem(req, timeout=self.timeout)

    def delete_subsystem(self, nqn: str, force: bool = False):
        """Delete a subsystem."""
        req = gw.delete_subsystem_req(
            subsystem_nqn=nqn,
            force=force
        )
        return self.stub.delete_subsystem(req, timeout=self.timeout)

    def change_subsystem_key(self, nqn: str, dhchap_key: Optional[str] = None):
        """Change subsystem authentication key."""
        req = gw.change_subsystem_key_req(subsystem_nqn=nqn)
        if dhchap_key is not None:
            req.dhchap_key = dhchap_key
        return self.stub.change_subsystem_key(req, timeout=self.timeout)

    def list_subsystems(self, subsystem_nqn: Optional[str] = None,
                        serial_number: Optional[str] = None):
        """List subsystems."""
        req = gw.list_subsystems_req()
        if subsystem_nqn is not None:
            req.subsystem_nqn = subsystem_nqn
        if serial_number is not None:
            req.serial_number = serial_number
        return self.stub.list_subsystems(req, timeout=self.timeout)

    def get_subsystems(self):
        """Get all subsystems info."""
        req = gw.get_subsystems_req()
        return self.stub.get_subsystems(req, timeout=self.timeout)

    # ---------- Host Management ----------

    def add_host(self, nqn: str, host_nqn: str, psk: Optional[str] = None,
                 dhchap_key: Optional[str] = None, psk_encrypted: bool = False,
                 key_encrypted: bool = False):
        """Add a host to a subsystem."""
        req = gw.add_host_req(
            subsystem_nqn=nqn,
            host_nqn=host_nqn
        )
        if psk is not None:
            req.psk = psk
            req.psk_encrypted = psk_encrypted
        if dhchap_key is not None:
            req.dhchap_key = dhchap_key
            req.key_encrypted = key_encrypted

        return self.stub.add_host(req, timeout=self.timeout)

    def remove_host(self, nqn: str, host_nqn: str):
        """Remove a host from a subsystem."""
        req = gw.remove_host_req(
            subsystem_nqn=nqn,
            host_nqn=host_nqn
        )
        return self.stub.remove_host(req, timeout=self.timeout)

    def change_host_key(self, nqn: str, host_nqn: str, dhchap_key: Optional[str] = None):
        """Change host authentication key."""
        req = gw.change_host_key_req(
            subsystem_nqn=nqn,
            host_nqn=host_nqn
        )
        if dhchap_key is not None:
            req.dhchap_key = dhchap_key
        return self.stub.change_host_key(req, timeout=self.timeout)

    def list_hosts(self, subsystem: str, clear_alerts: bool = False):
        """List hosts in a subsystem."""
        req = gw.list_hosts_req(
            subsystem=subsystem,
            clear_alerts=clear_alerts
        )
        return self.stub.list_hosts(req, timeout=self.timeout)

    # ---------- Listener Management ----------

    def create_listener(self, nqn: str, host_name: str, traddr: str,
                        adrfam: Optional[str] = None, trsvcid: Optional[int] = None,
                        secure: bool = False, verify_host_name: bool = False):
        """Create a listener for a subsystem."""
        req = gw.create_listener_req(
            nqn=nqn,
            host_name=host_name,
            traddr=traddr,
            secure=secure,
            verify_host_name=verify_host_name
        )
        
        # Map address family string to enum
        if adrfam is not None:
            if adrfam.lower() == "ipv4":
                req.adrfam = gw.AddressFamily.ipv4
            elif adrfam.lower() == "ipv6":
                req.adrfam = gw.AddressFamily.ipv6
                
        if trsvcid is not None:
            req.trsvcid = trsvcid

        return self.stub.create_listener(req, timeout=self.timeout)

    def delete_listener(self, nqn: str, host_name: str, traddr: str,
                        adrfam: Optional[str] = None, trsvcid: Optional[int] = None,
                        force: bool = False):
        """Delete a listener from a subsystem."""
        req = gw.delete_listener_req(
            nqn=nqn,
            host_name=host_name,
            traddr=traddr,
            force=force
        )
        
        # Map address family string to enum
        if adrfam is not None:
            if adrfam.lower() == "ipv4":
                req.adrfam = gw.AddressFamily.ipv4
            elif adrfam.lower() == "ipv6":
                req.adrfam = gw.AddressFamily.ipv6
                
        if trsvcid is not None:
            req.trsvcid = trsvcid

        return self.stub.delete_listener(req, timeout=self.timeout)

    def list_listeners(self, subsystem: str):
        """List listeners in a subsystem."""
        req = gw.list_listeners_req(subsystem=subsystem)
        return self.stub.list_listeners(req, timeout=self.timeout)

    # ---------- Namespace Management ----------

    def namespace_add(self, rbd_pool_name: str, rbd_image_name: str, 
                      subsystem_nqn: str, nsid: Optional[int] = None,
                      block_size: int = 512, uuid: Optional[str] = None,
                      anagrpid: Optional[int] = None, create_image: bool = False,
                      size: Optional[int] = None, force: bool = False,
                      no_auto_visible: bool = False, trash_image: bool = False,
                      disable_auto_resize: bool = False, read_only: bool = False):
        """Add a namespace to a subsystem."""
        req = gw.namespace_add_req(
            rbd_pool_name=rbd_pool_name,
            rbd_image_name=rbd_image_name,
            subsystem_nqn=subsystem_nqn,
            block_size=block_size,
            create_image=create_image,
            force=force,
            no_auto_visible=no_auto_visible,
            trash_image=trash_image,
            disable_auto_resize=disable_auto_resize,
            read_only=read_only
        )
        
        if nsid is not None:
            req.nsid = nsid
        if uuid is not None:
            req.uuid = uuid
        if anagrpid is not None:
            req.anagrpid = anagrpid
        if size is not None:
            req.size = size

        response = self.stub.namespace_add(req, timeout=self.timeout)
        
        # Check response status
        if response.status != 0:
            raise RuntimeError(f"Failed to add namespace: {response.error_message}")
            
        return response.nsid

    def namespace_delete(self, subsystem_nqn: str, nsid: int, i_am_sure: bool = False):
        """Delete a namespace from a subsystem."""
        req = gw.namespace_delete_req(
            subsystem_nqn=subsystem_nqn,
            nsid=nsid,
            i_am_sure=i_am_sure
        )
        return self.stub.namespace_delete(req, timeout=self.timeout)

    def namespace_resize(self, subsystem_nqn: str, nsid: int, new_size: int):
        """Resize a namespace."""
        req = gw.namespace_resize_req(
            subsystem_nqn=subsystem_nqn,
            nsid=nsid,
            new_size=new_size
        )
        return self.stub.namespace_resize(req, timeout=self.timeout)

    def namespace_add_host(self, subsystem_nqn: str, nsid: int, host_nqn: str,
                           force: bool = False):
        """Add a host to a namespace."""
        req = gw.namespace_add_host_req(
            subsystem_nqn=subsystem_nqn,
            nsid=nsid,
            host_nqn=host_nqn,
            force=force
        )
        return self.stub.namespace_add_host(req, timeout=self.timeout)

    def namespace_delete_host(self, subsystem_nqn: str, nsid: int, host_nqn: str):
        """Remove a host from a namespace."""
        req = gw.namespace_delete_host_req(
            subsystem_nqn=subsystem_nqn,
            nsid=nsid,
            host_nqn=host_nqn
        )
        return self.stub.namespace_delete_host(req, timeout=self.timeout)

    def namespace_set_qos_limits(self, subsystem_nqn: str, nsid: int,
                                 rw_ios_per_second: Optional[int] = None,
                                 rw_mbytes_per_second: Optional[int] = None,
                                 r_mbytes_per_second: Optional[int] = None,
                                 w_mbytes_per_second: Optional[int] = None,
                                 force: bool = False):
        """Set QoS limits for a namespace."""
        req = gw.namespace_set_qos_req(
            subsystem_nqn=subsystem_nqn,
            nsid=nsid,
            force=force
        )
        
        if rw_ios_per_second is not None:
            req.rw_ios_per_second = rw_ios_per_second
        if rw_mbytes_per_second is not None:
            req.rw_mbytes_per_second = rw_mbytes_per_second
        if r_mbytes_per_second is not None:
            req.r_mbytes_per_second = r_mbytes_per_second
        if w_mbytes_per_second is not None:
            req.w_mbytes_per_second = w_mbytes_per_second

        return self.stub.namespace_set_qos_limits(req, timeout=self.timeout)

    def namespace_change_load_balancing_group(self, subsystem_nqn: str, nsid: int,
                                              anagrpid: int, auto_lb_logic: bool = False):
        """Change namespace's load balancing group."""
        req = gw.namespace_change_load_balancing_group_req(
            subsystem_nqn=subsystem_nqn,
            nsid=nsid,
            anagrpid=anagrpid,
            auto_lb_logic=auto_lb_logic
        )
        return self.stub.namespace_change_load_balancing_group(req, timeout=self.timeout)

    def namespace_change_visibility(self, subsystem_nqn: str, nsid: int,
                                    auto_visible: bool, force: bool = False):
        """Change namespace visibility."""
        req = gw.namespace_change_visibility_req(
            subsystem_nqn=subsystem_nqn,
            nsid=nsid,
            auto_visible=auto_visible,
            force=force
        )
        return self.stub.namespace_change_visibility(req, timeout=self.timeout)

    def list_namespaces(self, subsystem: str, nsid: Optional[int] = None,
                        uuid: Optional[str] = None):
        """List namespaces in a subsystem."""
        req = gw.list_namespaces_req(subsystem=subsystem)
        if nsid is not None:
            req.nsid = nsid
        if uuid is not None:
            req.uuid = uuid
        return self.stub.list_namespaces(req, timeout=self.timeout)

    def namespace_get_io_stats(self, subsystem_nqn: str, nsid: int):
        """Get I/O statistics for a namespace."""
        req = gw.namespace_get_io_stats_req(
            subsystem_nqn=subsystem_nqn,
            nsid=nsid
        )
        return self.stub.namespace_get_io_stats(req, timeout=self.timeout)

    # ---------- Connection Management ----------

    def list_connections(self, subsystem: str):
        """List connections to a subsystem."""
        req = gw.list_connections_req(subsystem=subsystem)
        return self.stub.list_connections(req, timeout=self.timeout)

    # ---------- Gateway Management ----------

    def get_gateway_info(self, cli_version: Optional[str] = None):
        """Get gateway information."""
        req = gw.get_gateway_info_req()
        if cli_version is not None:
            req.cli_version = cli_version
        return self.stub.get_gateway_info(req, timeout=self.timeout)

    def get_gateway_log_level(self):
        """Get gateway log level."""
        req = gw.get_gateway_log_level_req()
        return self.stub.get_gateway_log_level(req, timeout=self.timeout)

    def set_gateway_log_level(self, log_level: str):
        """Set gateway log level."""
        # Map string to GwLogLevel enum
        level_map = {
            "notset": gw.GwLogLevel.notset,
            "debug": gw.GwLogLevel.debug,
            "info": gw.GwLogLevel.info,
            "warning": gw.GwLogLevel.warning,
            "error": gw.GwLogLevel.error,
            "critical": gw.GwLogLevel.critical,
        }
        
        if log_level.lower() not in level_map:
            raise ValueError(f"Invalid log level: {log_level}")
            
        req = gw.set_gateway_log_level_req(log_level=level_map[log_level.lower()])
        return self.stub.set_gateway_log_level(req, timeout=self.timeout)

    def get_gateway_stats(self):
        """Get gateway statistics."""
        req = gw.get_gateway_stats_req()
        return self.stub.get_gateway_stats(req, timeout=self.timeout)

    # ---------- Logging Management ----------

    def get_spdk_nvmf_log_flags_and_level(self, all_log_flags: bool = False):
        """Get SPDK NVMf log flags and level."""
        req = gw.get_spdk_nvmf_log_flags_and_level_req(all_log_flags=all_log_flags)
        return self.stub.get_spdk_nvmf_log_flags_and_level(req, timeout=self.timeout)

    def disable_spdk_nvmf_logs(self, extra_log_flags: list = None):
        """Disable SPDK NVMf logs."""
        req = gw.disable_spdk_nvmf_logs_req()
        if extra_log_flags:
            req.extra_log_flags.extend(extra_log_flags)
        return self.stub.disable_spdk_nvmf_logs(req, timeout=self.timeout)

    def set_spdk_nvmf_logs(self, log_level: Optional[str] = None,
                           print_level: Optional[str] = None,
                           extra_log_flags: list = None):
        """Set SPDK NVMf logs."""
        req = gw.set_spdk_nvmf_logs_req()
        
        # Map string log levels to LogLevel enum
        level_map = {
            "error": gw.LogLevel.ERROR,
            "warning": gw.LogLevel.WARNING,
            "notice": gw.LogLevel.NOTICE,
            "info": gw.LogLevel.INFO,
            "debug": gw.LogLevel.DEBUG,
        }
        
        if log_level and log_level.lower() in level_map:
            req.log_level = level_map[log_level.lower()]
        if print_level and print_level.lower() in level_map:
            req.print_level = level_map[print_level.lower()]
        if extra_log_flags:
            req.extra_log_flags.extend(extra_log_flags)
            
        return self.stub.set_spdk_nvmf_logs(req, timeout=self.timeout)

    # ---------- ANA (Asymmetric Namespace Access) Management ----------

    def set_ana_state(self, states: list):
        """Set ANA states for subsystems and groups."""
        ana_states = []
        
        for state_info in states:
            nqn = state_info.get('nqn')
            group_states = state_info.get('states', [])
            
            ana_group_states = []
            for group_state in group_states:
                grp_id = group_state.get('grp_id')
                state = group_state.get('state')
                
                # Map state string to ana_state enum
                state_map = {
                    "optimized": gw.ana_state.OPTIMIZED,
                    "non_optimized": gw.ana_state.NON_OPTIMIZED,
                    "inaccessible": gw.ana_state.INACCESSIBLE,
                    "unset": gw.ana_state.UNSET,
                }
                
                if isinstance(state, str) and state.lower() in state_map:
                    state_enum = state_map[state.lower()]
                else:
                    state_enum = state  # Assume it's already the enum value
                
                ana_group_states.append(
                    gw.ana_group_state(grp_id=grp_id, state=state_enum)
                )
            
            ana_states.append(
                gw.nqn_ana_states(nqn=nqn, states=ana_group_states)
            )
        
        req = gw.ana_info(states=ana_states)
        return self.stub.set_ana_state(req, timeout=self.timeout)

    # ---------- Context Manager Support ----------

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
