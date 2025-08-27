## Description of the Repo:

# Hello everyone, In this Repo I am going to create a code for driver that consumes storage 
# from NvmeOf in ceph to the Openstack environment

# In this for client communication, we have used the proto files from the actual ceph-nvmeof github library
# Located at the following location on github: https://github.com/ceph/ceph-nvmeof/blob/devel/control/proto/gateway.proto

# Dummy "local.conf" file is located in the same repo that I used to deployment devstack environment

--------------------------------------------------------------
## Pre-requisites on how to generate some of the files:

1. To generate the gateway_pb2* files using the proto library, you can use the following python command:

```
python -m grpc_tools.protoc -I. --python_out=. --grpc_python_out=. proto/gateway.proto
```

2. Once the files are generated, move them up to the previous driver directory

```
$ mv proto/gateway_pb2* .
```

3. Lastly, modify the gateway_pb2_grpc.py file as below after creating them from ".proto"
    # Before
```
from proto import gateway_pb2 as proto_dot_gateway__pb2
```

    # After
```
from . import gateway_pb2 as proto_dot_gateway__pb2
```

--------------------------------------------------------------------------------------

## After the proto files been generated, next how the code hierary structure should looks like in the devstack

# Under the following folder: /opt/stack/cinder/cinder/volume/drivers/

1. Either create a new directory or make use of existing Ceph. (Prefer to create a new one for easy of management)

```
$ cd /opt/stack/cinder/cinder/volume/drivers/
$ mkdir nvmeof
```

2. Ensure the files copied as it is in this directory.

```
root@osp-node1:/opt/stack/cinder/cinder/volume/drivers/nvmeof# tree .
.
├── ceph_nvmeof_grpc_rbd.py
├── gateway_pb2.py
├── gateway_pb2_grpc.py
├── grpc_client.py
└── proto
    └── gateway.proto

2 directories, 5 files
```

3. The local.conf file can be placed at the following location in devstack

```
ls /opt/stack/devstack/local.conf
```

---------------------------------------------------------------------------------------
## Testing steps in the deployment environment

1. Source or login to the Openstack environment

```
$ su - stack
$ cd devstack
$ . openrc admin admin
```

2. Create a volume type for nvmeof and set the volume_backend_name to NVMEOF_RBD (same as mentioned in the local.conf)

```
$ openstack volume type create nvmeofrbd
$ openstack volume type set --property volume_backend_name=NVMEOF_RBD nvmeofrbd
```

3. To make use of NvmeOf on the openstack hosts, ensure that the nvme-cli package is installed
    # For ubuntu
```
sudo apt install -y nvme-cli
```
    $ For RHEL
```
sudo dnf install nvme-cli
```

4. Create a test volume on our backend

```
$ openstack volume create --type nvmeofrbd --size 1 test-nvmeof
```


5. Boot a tiny VM and attach the volume

```
$ openstack server create --flavor m1.tiny --image cirros-0.5.2 --network private nvmevm
$ openstack server add volume nvmevm test-nvmeof
```

6. # Inside the VM host (compute), you should see an NVMe multipath device after attach.
    # On the DevStack host:

```
sudo nvme list
```
    # To validate the device been attached to VM
```
$ virsh list <-- From here get the VM-instance name
$ virsh dumpxml <VM-instance-name> | grep vd
or
$ virsh domblklist <VM-instance-name>
```