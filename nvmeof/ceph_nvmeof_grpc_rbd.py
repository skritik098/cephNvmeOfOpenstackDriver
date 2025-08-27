# /opt/stack/cinder/cinder/volume/drivers/nvmeof/ceph_nvmeof_grpc_rbd.py
#
# Cinder NVMe-oF (Ceph gateway gRPC) driver that ALSO manages the RBD image
# by subclassing the built-in RBDDriver for lifecycle (create/clone/delete/resize).
#
from oslo_config import cfg
from oslo_log import log as logging
from cinder import exception
from cinder.volume.drivers.rbd import RBDDriver

from .grpc_client import NvmeofGrpcClient

LOG = logging.getLogger(__name__)

nvmeof_opts = [
    # gRPC endpoint & security
    cfg.StrOpt('gw_address', help='Gateway gRPC host:port (e.g. 10.0.0.50:5500)', required=True),
    cfg.BoolOpt('gw_mtls', default=False, help='Use mTLS for gRPC'),
    cfg.StrOpt('gw_client_cert', default=None),
    cfg.StrOpt('gw_client_key', default=None),
    cfg.StrOpt('gw_ca_cert', default=None),

    # Subsystem model
    cfg.StrOpt('subsystem_nqn',
               help='Subsystem NQN to export into. '
                    'If unset, driver will use a per-project NQN.',
               default=None),
    cfg.BoolOpt('subsystem_per_volume',
               default=False,
               help='If True, create a distinct subsystem per volume (lab/debug).'),

    # Listener visible to computes
    cfg.StrOpt('transport', default='tcp', help='NVMe transport (tcp/rdma), default tcp'),
    cfg.StrOpt('transport_addr', help='NVMe/TCP portal address (compute-reachable IP)', required=True),
    cfg.PortOpt('transport_port', default=4420, help='NVMe/TCP service port'),
    cfg.StrOpt('addr_family', default='ipv4', help='ipv4 or ipv6'),
    cfg.BoolOpt('ensure_listener', default=True, help='Ensure listener exists on attach'),

    # Host ACL
    cfg.BoolOpt('acl_add_connector_host', default=True,
                help='Add Nova connector host NQN to subsystem on attach'),
    cfg.ListOpt('acl_static_hosts', default=[],
                help='Additional host NQNs to permit'),

    # Subsystem options
    cfg.IntOpt('max_namespaces', default=1024),
    cfg.BoolOpt('enable_ha', default=False),
    cfg.BoolOpt('no_group_append', default=False),
    cfg.StrOpt('dhchap_key', default=None),
    cfg.BoolOpt('key_encrypted', default=False),

    # Namespace options
    cfg.IntOpt('block_size', default=512, help='Block size for namespaces'),
    cfg.BoolOpt('create_image', default=False, help='Create RBD image if it does not exist'),
    cfg.BoolOpt('no_auto_visible', default=False, help='Disable auto visibility for namespaces'),
    cfg.BoolOpt('force_namespace_add', default=False, help='Force namespace addition even if RBD image is already used'),

    # Cleanup knobs
    cfg.BoolOpt('delete_subsystem_on_last_detach', default=False,
                help='If True, delete subsystem on terminate_connection when no namespaces remain.'),
    # Add this new configuration option to your nvmeof_opts list
    cfg.BoolOpt('update_listener_on_attach', default=True,
               help='Update listener configuration during volume attach to ensure accessibility from target host'),
    cfg.BoolOpt('delete_listener_on_last_detach', default=False,
               help='Delete listener when no namespaces remain in subsystem (not recommended for production)'),

]

CONF = cfg.CONF
CONF.register_opts(nvmeof_opts, group='NVMEOF_RBD')  # Changed to match the error message


class CephNvmeofGrpcRBDDriver(RBDDriver):
    """RBD backend + NVMe-oF export via Ceph gateway gRPC."""

    VERSION = '2.0.0'
    CI_WIKI_NAME = "ceph-nvmeof-grpc-rbd"

    def __init__(self, *args, **kwargs):
        super(CephNvmeofGrpcRBDDriver, self).__init__(*args, **kwargs)
        self.configuration.append_config_values(nvmeof_opts)
        self._gw = None

    # ---------- helpers ----------

    @property
    def gw(self) -> NvmeofGrpcClient:
        if self._gw is None:
            # Access configuration options directly from self.configuration
            self._gw = NvmeofGrpcClient(
                server_address=self.configuration.gw_address,
                mtls=self.configuration.gw_mtls,
                client_cert=self.configuration.gw_client_cert,
                client_key=self.configuration.gw_client_key,
                ca_cert=self.configuration.gw_ca_cert,
            )
        return self._gw

    def _nqn_for(self, volume):
        if self.configuration.subsystem_per_volume:
            base = self.configuration.subsystem_nqn or "nqn.2014-08.org.openstack"
            return f"{base}:vol:{volume.id}"
        # default: per-project or explicit NQN
        if self.configuration.subsystem_nqn:
            return self.configuration.subsystem_nqn
        return f"nqn.2014-08.org.openstack:proj:{volume.project_id}"

    def _get_actual_nqn(self, base_nqn):
        """Get the actual subsystem NQN that might have group suffix appended."""
        try:
            # List subsystems to find the actual NQN (might have group suffix)
            subsystems_resp = self.gw.list_subsystems()
            if hasattr(subsystems_resp, 'subsystems'):
                for subsys in subsystems_resp.subsystems:
                    if hasattr(subsys, 'nqn'):
                        # Check if this subsystem matches our base NQN
                        if subsys.nqn == base_nqn or subsys.nqn.startswith(base_nqn + "."):
                            return subsys.nqn
            # If not found, return the base NQN (might be a new subsystem)
            return base_nqn
        except Exception as e:
            LOG.debug(f"Failed to get actual NQN for {base_nqn}: {e}")
            return base_nqn

    # Add this helper method to your CephNvmeofGrpcRBDDriver class
    def _ensure_listener_for_host(self, actual_nqn, connector):
        """
        Ensure listener exists and is accessible from the target host.
        Updates listener if needed based on connector information.
        """
        if not self.configuration.ensure_listener:
            return
    
        # Determine the best transport address for this connector/host
        target_transport_addr = self._get_transport_addr_for_connector(connector)
        
        try:
            # Check if listener already exists
            listeners = self.gw.list_listeners(actual_nqn)
            existing_listener = None
            
            if hasattr(listeners, 'listeners'):
                for listener in listeners.listeners:
                    if (hasattr(listener, 'traddr') and 
                        hasattr(listener, 'trsvcid') and
                        listener.trsvcid == str(self.configuration.transport_port)):
                        existing_listener = listener
                        break
            
            gateway_host = self.configuration.gw_address.split(':')[0]
            
            if existing_listener:
                # Check if we need to update the listener
                if existing_listener.traddr != target_transport_addr:
                    if self.configuration.update_listener_on_attach:
                        LOG.info(f"Updating listener from {existing_listener.traddr} to {target_transport_addr}")
                        # Delete old listener
                        try:
                            self.gw.delete_listener(actual_nqn, existing_listener.traddr, 
                                                  existing_listener.trsvcid)
                        except Exception as e:
                            LOG.debug(f"Failed to delete old listener: {e}")
                        
                        # Create new listener
                        resp = self.gw.create_listener(
                            nqn=actual_nqn,
                            host_name=gateway_host,
                            traddr=target_transport_addr,
                            adrfam=self.configuration.addr_family,
                            trsvcid=self.configuration.transport_port,
                        )
                        self._check_grpc_response(resp, "CreateListener")
                        LOG.info(f"Updated listener for {actual_nqn} to {target_transport_addr}:{self.configuration.transport_port}")
                    else:
                        LOG.warning(f"Listener exists with different address {existing_listener.traddr}, but update_listener_on_attach is disabled")
                else:
                    LOG.debug(f"Listener already exists with correct address: {target_transport_addr}")
            else:
                # Create new listener
                resp = self.gw.create_listener(
                    nqn=actual_nqn,
                    host_name=gateway_host,
                    traddr=target_transport_addr,
                    adrfam=self.configuration.addr_family,
                    trsvcid=self.configuration.transport_port,
                )
                self._check_grpc_response(resp, "CreateListener")
                LOG.info(f"Created listener for {actual_nqn} on {target_transport_addr}:{self.configuration.transport_port}")
                
        except Exception as e:
            if "already exists" not in str(e).lower():
                LOG.warning(f"Listener management failed: {e}")
            else:
                LOG.debug("Listener management completed")
    
    def _get_transport_addr_for_connector(self, connector):
        """
        Determine the best transport address for the given connector.
        This could be enhanced to support multiple networks, host-specific addressing, etc.
        """
        # For now, use the configured transport_addr
        # In the future, this could be enhanced to:
        # 1. Look up host-specific transport addresses from a mapping
        # 2. Select from multiple available transport addresses
        # 3. Consider network topology/reachability
        
        # You could extend this based on connector information:
        # host_ip = connector.get('ip', None)
        # host_name = connector.get('host', None)
        # 
        # # Example: host-specific transport address mapping
        # host_transport_map = getattr(self.configuration, 'host_transport_map', {})
        # if host_name in host_transport_map:
        #     return host_transport_map[host_name]
        
        return self.configuration.transport_addr
    
    def _cleanup_listener_if_needed(self, actual_nqn):
        """
        Optionally clean up listener if no namespaces remain and configured to do so.
        """
        if not self.configuration.delete_listener_on_last_detach:
            return
            
        try:
            # Check if any namespaces remain
            ns_list = self.gw.list_namespaces(actual_nqn)
            if hasattr(ns_list, 'namespaces') and len(ns_list.namespaces) == 0:
                # No namespaces left, remove listener
                listeners = self.gw.list_listeners(actual_nqn)
                if hasattr(listeners, 'listeners'):
                    for listener in listeners.listeners:
                        try:
                            self.gw.delete_listener(actual_nqn, listener.traddr, listener.trsvcid)
                            LOG.info(f"Deleted listener {listener.traddr}:{listener.trsvcid} from empty subsystem {actual_nqn}")
                        except Exception as e:
                            LOG.debug(f"Failed to delete listener: {e}")
            else:
                LOG.debug(f"Subsystem {actual_nqn} still has namespaces, keeping listener")
        except Exception as e:
            LOG.debug(f"Listener cleanup check failed: {e}")
    

#    def _serial_for(self, volume):
#        return f"CINDER{volume.id[:16]}".upper()

    # Modified the serial generation code
    def _serial_for(self, volume):
        # Remove hyphens from the UUID to create a valid serial number
        clean_id = volume.id[:16].replace('-', '')
        return f"CINDER{clean_id}".upper()

    def _parse_pool_image(self, volume):
        # RBDDriver sets provider_location to "pool/image"
        if volume.provider_location and "/" in volume.provider_location:
            pool, image = volume.provider_location.split("/", 1)
            return pool, image
        # Fallbacks
        pool = self.configuration.rbd_pool
        image = volume.name
        return pool, image

    def _check_grpc_response(self, response, operation):
        """Check gRPC response status and raise exception if failed."""
        if hasattr(response, 'status') and response.status != 0:
            error_msg = getattr(response, 'error_message', 'Unknown error')
            LOG.error(f"{operation} failed with status {response.status}: {error_msg}")
            raise exception.VolumeBackendAPIException(
                data=f"{operation} failed: {error_msg}"
            )

    # ---------- validation ----------

    def check_for_setup_error(self):
        super(CephNvmeofGrpcRBDDriver, self).check_for_setup_error()
        missing = []
        if not self.configuration.gw_address:
            missing.append('gw_address')
        if not self.configuration.rbd_pool:
            missing.append('rbd_pool')
        if not self.configuration.transport_addr:
            missing.append('transport_addr')
        if missing:
            raise exception.InvalidConfigurationValue(
                option=", ".join(missing), value="(required)"
            )

        # Test gateway connectivity
        try:
            info = self.gw.get_gateway_info()
            LOG.info(f"Connected to Ceph NVMe-oF Gateway: {info.name} v{info.version}")
        except Exception as e:
            LOG.error(f"Failed to connect to gateway at {self.configuration.gw_address}: {e}")
            raise exception.VolumeBackendAPIException(
                data=f"Gateway connection failed: {e}"
            )

    # ---------- lifecycle overrides (RBD image via parent) ----------

    def create_volume(self, volume):
        """Create the RBD image using the parent RBDDriver."""
        return super(CephNvmeofGrpcRBDDriver, self).create_volume(volume)

    def delete_volume(self, volume):
        """Delete NVMe namespace (best-effort), then remove RBD image."""
        base_nqn = self._nqn_for(volume)
        actual_nqn = self._get_actual_nqn(base_nqn)
        
        # Best-effort: try to find and delete the namespace if present
        try:
            ns_list = self.gw.list_namespaces(actual_nqn)
            self._check_grpc_response(ns_list, "ListNamespaces")
            
            pool, image = self._parse_pool_image(volume)
            # Walk through the returned namespaces
            found_nsid = None
            for ns in ns_list.namespaces:
                # Use the correct field names from the proto
                if ns.rbd_pool_name == pool and ns.rbd_image_name == image:
                    found_nsid = ns.nsid
                    break
                    
            if found_nsid is not None:
                resp = self.gw.namespace_delete(actual_nqn, found_nsid, i_am_sure=True)
                self._check_grpc_response(resp, "NamespaceDelete")
                LOG.info(f"Deleted namespace {found_nsid} from subsystem {actual_nqn}")
                
        except Exception as e:
            LOG.debug(f"Namespace cleanup skipped/failed for volume {volume.id}: {e}")

        # Optional: cleanup subsystem (if you model one subsystem per volume)
        if self.configuration.subsystem_per_volume and \
           self.configuration.delete_subsystem_on_last_detach:
            try:
                resp = self.gw.delete_subsystem(base_nqn, force=True)
                self._check_grpc_response(resp, "DeleteSubsystem")
                LOG.info(f"Deleted subsystem {base_nqn}")
            except Exception as e:
                LOG.debug(f"DeleteSubsystem ignored for {base_nqn}: {e}")

        # Finally delete the RBD image
        return super(CephNvmeofGrpcRBDDriver, self).delete_volume(volume)

    # ---------- attach/detach path (export via NVMe-oF gRPC) ----------

    def initialize_connection(self, volume, connector, **kwargs):
        """
        Ensure subsystem, listener, host ACL, and namespace exist,
        then return NVMe-oF connection properties for os-brick.
        """
        base_nqn = self._nqn_for(volume)
        serial = self._serial_for(volume)
    
        # 1) Create/ensure subsystem
        try:
            resp = self.gw.create_subsystem(
                nqn=base_nqn,
                serial_number=serial,
                max_namespaces=self.configuration.max_namespaces,
                enable_ha=self.configuration.enable_ha,
                no_group_append=self.configuration.no_group_append,
                dhchap_key=self.configuration.dhchap_key,
                key_encrypted=self.configuration.key_encrypted,
            )
            self._check_grpc_response(resp, "CreateSubsystem")
            LOG.debug(f"Created/ensured subsystem {base_nqn}")
        except Exception as e:
            # Check if subsystem already exists - this might be expected
            if "already exists" not in str(e).lower():
                LOG.error(f"CreateSubsystem failed for {base_nqn}: {e}")
                raise exception.VolumeBackendAPIException(
                    data=f"Failed to create subsystem: {e}"
                )
            else:
                LOG.debug(f"Subsystem {base_nqn} already exists")
    
        # 2) Get the actual NQN (might have group suffix)
        actual_nqn = self._get_actual_nqn(base_nqn)
        LOG.debug(f"Using actual NQN: {actual_nqn} (base: {base_nqn})")
    
        # 3) Host ACL
        host_nqn = connector.get('nqn') or connector.get('hostnqn') or connector.get('host_NQN')
        if self.configuration.acl_add_connector_host and host_nqn:
            try:
                resp = self.gw.add_host(actual_nqn, host_nqn, dhchap_key=self.configuration.dhchap_key)
                self._check_grpc_response(resp, "AddHost")
                LOG.debug(f"Added host {host_nqn} to subsystem {actual_nqn}")
            except Exception as e:
                if "already exists" not in str(e).lower():
                    LOG.warning(f"AddHost failed for {host_nqn}: {e}")
                else:
                    LOG.debug(f"Host {host_nqn} already exists in subsystem")
    
        # Add static hosts
        for extra in self.configuration.acl_static_hosts:
            try:
                resp = self.gw.add_host(actual_nqn, extra)
                self._check_grpc_response(resp, "AddHost")
                LOG.debug(f"Added static host {extra} to subsystem {actual_nqn}")
            except Exception as e:
                LOG.debug(f"AddHost ignored for extra host {extra}: {e}")
    
        # 4) Listener management - ensure listener exists and is correctly configured
        target_transport_addr = self._get_transport_addr_for_connector(connector)
    
        if self.configuration.ensure_listener:
            try:
                # Check if listener already exists
                listeners = self.gw.list_listeners(actual_nqn)
                existing_listener = None
                listener_needs_update = False
    
                if hasattr(listeners, 'listeners'):
                    for listener in listeners.listeners:
                        if (hasattr(listener, 'traddr') and
                            hasattr(listener, 'trsvcid') and
                            listener.trsvcid == str(self.configuration.transport_port)):
                            existing_listener = listener
                            if listener.traddr != target_transport_addr:
                                listener_needs_update = True
                            break
    
                gateway_host = self.configuration.gw_address.split(':')[0]
    
                if existing_listener and listener_needs_update:
                    # Update listener if configured to do so
                    if getattr(self.configuration, 'update_listener_on_attach', True):
                        LOG.info(f"Updating listener from {existing_listener.traddr} to {target_transport_addr}")
                        # Delete old listener
                        try:
                            self.gw.delete_listener(actual_nqn, existing_listener.traddr,
                                                  existing_listener.trsvcid)
                            LOG.debug(f"Deleted old listener {existing_listener.traddr}:{existing_listener.trsvcid}")
                        except Exception as e:
                            LOG.debug(f"Failed to delete old listener: {e}")
    
                        # Create new listener
                        resp = self.gw.create_listener(
                            nqn=actual_nqn,
                            host_name=gateway_host,
                            traddr=target_transport_addr,
                            adrfam=self.configuration.addr_family,
                            trsvcid=self.configuration.transport_port,
                        )
                        self._check_grpc_response(resp, "CreateListener")
                        LOG.info(f"Updated listener for {actual_nqn} to {target_transport_addr}:{self.configuration.transport_port}")
                    else:
                        LOG.warning(f"Listener exists with different address {existing_listener.traddr}, but update disabled")
                        # Use the existing listener address instead
                        target_transport_addr = existing_listener.traddr
    
                elif not existing_listener:
                    # Create new listener
                    resp = self.gw.create_listener(
                        nqn=actual_nqn,
                        host_name=gateway_host,
                        traddr=target_transport_addr,
                        adrfam=self.configuration.addr_family,
                        trsvcid=self.configuration.transport_port,
                    )
                    self._check_grpc_response(resp, "CreateListener")
                    LOG.info(f"Created listener for {actual_nqn} on {target_transport_addr}:{self.configuration.transport_port}")
                else:
                    # Listener exists and is correct
                    LOG.debug(f"Listener already exists with correct address: {target_transport_addr}:{self.configuration.transport_port}")
    
            except Exception as e:
                if "already exists" not in str(e).lower():
                    LOG.warning(f"Listener management failed: {e}")
                else:
                    LOG.debug("Listener management completed")
    
        # 5) Namespace for the RBD image
        rbd_pool, rbd_image = self._parse_pool_image(volume)
        nsid = None
        actual_uuid = volume.id  # Default fallback
    
        try:
            nsid = self.gw.namespace_add(
                rbd_pool_name=rbd_pool,
                rbd_image_name=rbd_image,
                subsystem_nqn=actual_nqn,  # Use actual NQN with group suffix
                block_size=self.configuration.block_size,
                create_image=self.configuration.create_image,
                no_auto_visible=self.configuration.no_auto_visible,
                force=self.configuration.force_namespace_add,  # Allow forcing if configured
            )
            LOG.info(f"Added namespace {nsid} for {rbd_pool}/{rbd_image} to subsystem {actual_nqn}")
        except Exception as e:
            # Check if namespace already exists
            if "already used" in str(e).lower() or "already exists" in str(e).lower():
                LOG.debug(f"Namespace for {rbd_pool}/{rbd_image} already exists, finding existing nsid")
            else:
                LOG.error(f"NamespaceAdd failed: {e}")
                raise exception.VolumeBackendAPIException(
                    data=f"Failed to add namespace: {e}"
                )
    
        # 6) Get the actual namespace UUID by listing namespaces
        try:
            ns_list = self.gw.list_namespaces(actual_nqn)
            self._check_grpc_response(ns_list, "ListNamespaces")
    
            for ns in ns_list.namespaces:
                if ns.rbd_pool_name == rbd_pool and ns.rbd_image_name == rbd_image:
                    if nsid is None:  # If we didn't get nsid from creation
                        nsid = ns.nsid
                    # Try to get UUID from various possible fields
                    actual_uuid = (getattr(ns, 'uuid', None) or
                                  getattr(ns, 'nguid', None) or
                                  getattr(ns, 'eui64', None) or
                                  volume.id)  # Final fallback
                    LOG.info(f"Found namespace {nsid} with UUID {actual_uuid} for {rbd_pool}/{rbd_image}")
                    break
            else:
                # Namespace not found in list
                if nsid is None:
                    LOG.error(f"Namespace for {rbd_pool}/{rbd_image} not found in subsystem {actual_nqn}")
                    raise exception.VolumeBackendAPIException(
                        data=f"Namespace not found after creation"
                    )
                LOG.warning(f"Namespace {nsid} created but not found in listing, using volume UUID")
    
        except Exception as e:
            LOG.warning(f"Failed to get namespace UUID: {e}, using volume UUID as fallback")
            if nsid is None:
                raise exception.VolumeBackendAPIException(
                    data=f"Failed to determine namespace ID: {e}"
                )
    
        # Build os-brick connection properties with the actual transport address and UUID
        portal = (target_transport_addr,
                  str(self.configuration.transport_port),
                  self.configuration.transport)
    
        data = {
            'target_nqn': actual_nqn,
            'vol_uuid': actual_uuid,  # Use the actual namespace UUID
            'ns_id': int(nsid),
            'portals': [portal],  # Use the actual transport address
        }
    
        # Add host NQN if available for connector validation
        if host_nqn:
            data['host_nqn'] = host_nqn
    
        LOG.info(f"Connection data for volume {volume.id}: NQN={actual_nqn}, UUID={actual_uuid}, NSID={nsid}, Portal={target_transport_addr}:{self.configuration.transport_port}")
    
        return {
            'driver_volume_type': 'nvmeof',
            'data': data,
            'access_mode': 'rw',
            'discard': True,
        }

    def terminate_connection(self, volume, connector, **kwargs):
        """Remove namespace and (optionally) ACL/subsystem."""
        base_nqn = self._nqn_for(volume)
        actual_nqn = self._get_actual_nqn(base_nqn)

        # Find nsid by listing (we don't rely on stored metadata)
        try:
            ns_list = self.gw.list_namespaces(actual_nqn)
            self._check_grpc_response(ns_list, "ListNamespaces")
            
            pool, image = self._parse_pool_image(volume)
            found_nsid = None
            
            for ns in ns_list.namespaces:
                # Use correct field names from proto
                if ns.rbd_pool_name == pool and ns.rbd_image_name == image:
                    found_nsid = ns.nsid
                    break
                    
            if found_nsid is not None:
                resp = self.gw.namespace_delete(actual_nqn, found_nsid, i_am_sure=True)
                self._check_grpc_response(resp, "NamespaceDelete")
                LOG.info(f"Deleted namespace {found_nsid} from subsystem {actual_nqn}")
            else:
                LOG.warning(f"Namespace for {pool}/{image} not found in subsystem {actual_nqn}")
                
        except Exception as e:
            LOG.debug(f"Namespace delete skipped/failed for {volume.id}: {e}")

        # Remove connector host (best-effort)
        host_nqn = connector.get('nqn') or connector.get('hostnqn') or connector.get('host_NQN')
        if self.configuration.acl_add_connector_host and host_nqn:
            try:
                resp = self.gw.remove_host(actual_nqn, host_nqn)
                self._check_grpc_response(resp, "RemoveHost")
                LOG.debug(f"Removed host {host_nqn} from subsystem {actual_nqn}")
            except Exception as e:
                LOG.debug(f"RemoveHost ignored for {host_nqn}: {e}")

        # Optional listener cleanup (after namespace removal)
        self._cleanup_listener_if_needed(actual_nqn)

        
        # Optional subsystem cleanup (mostly for per-volume subsystems)
        if self.configuration.subsystem_per_volume and self.configuration.delete_subsystem_on_last_detach:
            try:
                # Check if any namespaces remain
                ns_list = self.gw.list_namespaces(actual_nqn)
                if hasattr(ns_list, 'namespaces') and len(ns_list.namespaces) == 0:
                    resp = self.gw.delete_subsystem(base_nqn, force=True)  # Use base NQN for delete
                    self._check_grpc_response(resp, "DeleteSubsystem")
                    LOG.info(f"Deleted empty subsystem {base_nqn}")
                else:
                    LOG.debug(f"Subsystem {actual_nqn} still has namespaces, not deleting")
            except Exception as e:
                LOG.debug(f"DeleteSubsystem ignored for {base_nqn}: {e}")

    # ---------- extend/resize ----------

    def extend_volume(self, volume, new_size):
        """Extend the RBD image and resize the namespace."""
        # First extend the RBD image using parent driver
        super(CephNvmeofGrpcRBDDriver, self).extend_volume(volume, new_size)
        
        # Then resize the namespace if it exists
        base_nqn = self._nqn_for(volume)
        actual_nqn = self._get_actual_nqn(base_nqn)
        
        try:
            ns_list = self.gw.list_namespaces(actual_nqn)
            self._check_grpc_response(ns_list, "ListNamespaces")
            
            pool, image = self._parse_pool_image(volume)
            found_nsid = None
            
            for ns in ns_list.namespaces:
                if ns.rbd_pool_name == pool and ns.rbd_image_name == image:
                    found_nsid = ns.nsid
                    break
                    
            if found_nsid is not None:
                # Convert size from GB to bytes
                new_size_bytes = new_size * 1024 * 1024 * 1024
                resp = self.gw.namespace_resize(actual_nqn, found_nsid, new_size_bytes)
                self._check_grpc_response(resp, "NamespaceResize")
                LOG.info(f"Resized namespace {found_nsid} to {new_size}GB")
            else:
                LOG.debug(f"Namespace not found for resize - volume {volume.id}")
                
        except Exception as e:
            LOG.warning(f"Failed to resize namespace for volume {volume.id}: {e}")
            # Don't raise here - the RBD image was successfully extended

    # ---------- capacity/stats ----------

    def get_volume_stats(self, refresh=False):
        stats = super(CephNvmeofGrpcRBDDriver, self).get_volume_stats(refresh=refresh)
        stats['storage_protocol'] = 'NVMeOF'
        stats['driver_version'] = self.VERSION
        
        # Add gateway info if available
        try:
            gw_info = self.gw.get_gateway_info()
            if hasattr(gw_info, 'version'):
                stats['gateway_version'] = gw_info.version
        except Exception:
            pass
            
        return stats

    # ---------- cleanup ----------

    def __del__(self):
        """Clean up gRPC connection."""
        if hasattr(self, '_gw') and self._gw is not None:
            try:
                self._gw.close()
            except Exception:
                pass
