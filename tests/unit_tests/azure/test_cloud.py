"""Tests related to pycloudlib.azure.cloud module."""

import datetime
from io import StringIO

import mock
import pytest
from azure.core.exceptions import ResourceNotFoundError

from pycloudlib.azure.cloud import Azure
from pycloudlib.azure.util import AzureCreateParams, AzureParams
from pycloudlib.errors import CloudSetupError

CONFIG = """\
[azure]

"""

RESOURCE_PARAMETERS_CONFIG = """\
[azure]
resource_parameters.subnet.properties.defaultOutboundAccess = false

[[azure.resource_parameters.public_ip_address.properties.ipTags]]
ipTagType = "RoutingPreference"
tag = "Internet"
"""

resource_client_mock = mock.MagicMock()
resource_group_mock = mock.MagicMock()
resource_mock = mock.MagicMock()

network_client_mock = mock.MagicMock()
network_group_mock = mock.MagicMock()
compute_client_mock = mock.MagicMock()


# Disable this one because we're intentionally testing a protected member
# pylint: disable=protected-access
@pytest.mark.mock_ssh_keys
class TestCreateNetworkInterfaceClient:
    """Tests covering _create_network_interface_client method."""

    @pytest.mark.parametrize(
        "inbound_ports",
        (
            ["3128", "8080"],
            None,
        ),
    )
    @mock.patch("pycloudlib.azure.util.get_client")
    def test_create_network_interface_with_inbound_ports(self, m_get_client, inbound_ports):
        """Test method handling of inbound_ports."""
        resource_client_mock = mock.MagicMock()
        resource_group_mock = mock.MagicMock()
        resource_mock = mock.MagicMock()

        network_client_mock = mock.MagicMock()
        network_group_mock = mock.MagicMock()
        compute_client_mock = mock.MagicMock()
        m_get_client.side_effect = [
            resource_client_mock,
            network_client_mock,
            compute_client_mock,
        ]

        type(resource_mock).name = mock.PropertyMock(return_value="resource_group")
        type(resource_client_mock).resource_groups = mock.PropertyMock(
            return_value=resource_group_mock
        )
        resource_group_mock.create_or_update.return_value = resource_mock
        resource_group_mock.get.return_value = resource_mock
        type(network_client_mock).network_security_groups = mock.PropertyMock(
            return_value=network_group_mock
        )

        cloud = Azure(
            tag="tag",
            timestamp_suffix=False,
            config_file=StringIO(CONFIG),
            region="location",
        )
        cloud._create_network_security_group(inbound_ports=inbound_ports)

        expected_security_rules = [
            {
                "name": "port-22",
                "properties": {
                    "priority": 300,
                    "protocol": "TCP",
                    "access": "Allow",
                    "direction": "Inbound",
                    "sourceAddressPrefix": "*",
                    "sourcePortRange": "*",
                    "destinationAddressPrefix": "*",
                    "destinationPortRange": "22",
                },
            },
        ]

        if inbound_ports:
            expected_security_rules.extend(
                [
                    {
                        "name": "port-3128",
                        "properties": {
                            "priority": 310,
                            "protocol": "TCP",
                            "access": "Allow",
                            "direction": "Inbound",
                            "sourceAddressPrefix": "*",
                            "sourcePortRange": "*",
                            "destinationAddressPrefix": "*",
                            "destinationPortRange": "3128",
                        },
                    },
                    {
                        "name": "port-8080",
                        "properties": {
                            "priority": 320,
                            "protocol": "TCP",
                            "access": "Allow",
                            "direction": "Inbound",
                            "sourceAddressPrefix": "*",
                            "sourcePortRange": "*",
                            "destinationAddressPrefix": "*",
                            "destinationPortRange": "8080",
                        },
                    },
                ]
            )

        expected_calls = [
            mock.call(
                resource_group_name="resource_group",
                network_security_group_name="tag-sgn",
                parameters={
                    "location": "location",
                    "properties": {
                        "securityRules": expected_security_rules,
                    },
                },
                api_version="2025-05-01",
            ),
        ]

        assert expected_calls == network_group_mock.begin_create_or_update.call_args_list


@pytest.mark.mock_ssh_keys
class TestResourceParameters:
    """Tests covering generic Azure resource parameters."""

    @mock.patch.object(Azure, "_create_resource_group")
    @mock.patch("pycloudlib.azure.util.get_client")
    def test_merge_precedence(self, _m_get_client, _m_create_resource_group):
        """Per-call parameters override constructor and config defaults."""
        cloud = Azure(
            tag="tag",
            timestamp_suffix=False,
            config_file=StringIO(RESOURCE_PARAMETERS_CONFIG),
            resource_parameters={"subnet": {"properties": {"defaultOutboundAccess": True}}},
        )

        create = cloud.network_client.subnets.begin_create_or_update
        cloud._create_subnet("vnet")
        assert create.call_args.args[3]["properties"]["defaultOutboundAccess"] is True
        cloud._create_subnet(
            "vnet",
            AzureCreateParams("subnet", "rg", {"properties": {"defaultOutboundAccess": False}}),
        )
        assert create.call_args.args[3] == {
            "properties": {
                "addressPrefix": "10.0.0.0/24",
                "defaultOutboundAccess": False,
            }
        }

    @pytest.mark.parametrize(
        "config, overrides, error",
        [
            ("", {"subent": {}}, "Unknown Azure resource parameter targets: subent"),
            ("resource_parameters = false", None, "resource_parameters must be a table"),
            ("resource_parameters.subnet = 1", {"subnet": {}}, "subnet must be a table"),
            ("", {"subnet": False}, "subnet must be a table"),
        ],
    )
    def test_invalid_parameters(self, config, overrides, error):
        """Reject invalid layers before merging them."""
        with pytest.raises(CloudSetupError, match=error):
            Azure(tag="tag", config_file=StringIO(CONFIG + config), resource_parameters=overrides)

    @mock.patch.object(Azure, "_create_resource_group")
    @mock.patch("pycloudlib.azure.util.get_client")
    def test_discovered_defaults(self, _client, _group, monkeypatch, tmp_path):
        """Complete credentials still allow resource defaults without changing region."""
        path = tmp_path / "pycloudlib.toml"
        path.write_text(RESOURCE_PARAMETERS_CONFIG.replace("[azure]", '[azure]\nregion = "eastus"'))
        monkeypatch.setenv("PYCLOUDLIB_CONFIG", str(path))
        cloud = Azure(
            tag="tag",
            subscription_id="id",
            client_id="id",
            client_secret="secret",
            tenant_id="tenant",
        )
        assert cloud.location == "centralus"
        assert cloud.resource_parameters["subnet"]["properties"]["defaultOutboundAccess"] is False

    @mock.patch.object(Azure, "_create_resource_group")
    @mock.patch("pycloudlib.azure.util.get_client")
    def test_virtual_machine_parameters(self, _client, _group):
        """Merge VM defaults before applying per-call parameters."""
        cloud = Azure(
            tag="tag",
            config_file=StringIO(CONFIG),
            resource_parameters={
                "virtual_machine": {"properties": {"evictionPolicy": "Delete", "priority": "Spot"}}
            },
        )
        cloud.key_pair = mock.Mock(public_key_content="ssh-rsa public-key")
        cloud._create_virtual_machine(
            image_id="Canonical:ubuntu-24_04-lts:server:latest",
            instance_type="Standard_D2s_v3",
            nic_ids=["nic-id"],
            user_data=None,
            name="vm-name",
            vm_params={"properties": {"priority": "Regular"}},
        )
        parameters = cloud.compute_client.virtual_machines.begin_create_or_update.call_args.args[2]
        assert parameters["properties"]["evictionPolicy"] == "Delete"
        assert parameters["properties"]["priority"] == "Regular"


@pytest.mark.mock_ssh_keys
@mock.patch(
    "pycloudlib.azure.util.get_client",
    side_effect=[
        resource_client_mock,
        network_client_mock,
        compute_client_mock,
    ],
)
class TestNonComputeParamsOverrides:
    def test_rg_params_override(self, _m_get_client):
        type(resource_mock).name = mock.PropertyMock(return_value="resource_group")
        type(resource_client_mock).resource_groups = mock.PropertyMock(
            return_value=resource_group_mock
        )
        resource_group_mock.create_or_update.return_value = resource_mock
        resource_group_mock.get.side_effect = ResourceNotFoundError()

        new_params = {"location": "new_location", "tags": {"name": "new-tag"}}
        new_rg = AzureParams("default-pyc-rg", new_params)
        cloud = Azure(
            tag="pyc-test",
            timestamp_suffix=False,
            resource_group_params=new_rg,
            config_file=StringIO(CONFIG),
        )
        cloud._create_resource_group()
        assert resource_group_mock.create_or_update.call_count == 2
        expected_calls = [
            mock.call(new_rg.name, new_rg.parameters),
            mock.call(
                cloud.tag + "-rg",
                {
                    "location": cloud.location,
                    "tags": {"name": cloud.tag},
                },
            ),
        ]
        assert expected_calls == resource_group_mock.create_or_update.call_args_list

    @pytest.mark.parametrize(
        "nsg_obj",
        (
            None,
            AzureCreateParams("nsg001", "new-nsg-rg", {"location": "new-nsg-location"}),
        ),
    )
    def test_nsg_params_override(self, _m_get_client, nsg_obj):
        type(network_client_mock).network_security_groups = mock.PropertyMock(
            return_value=network_group_mock
        )
        type(resource_mock).name = mock.PropertyMock(return_value="default-rg")
        type(resource_client_mock).resource_groups = mock.PropertyMock(
            return_value=resource_group_mock
        )
        resource_group_mock.create_or_update.return_value = resource_mock
        resource_group_mock.get.side_effect = ResourceNotFoundError()
        cloud = Azure(
            tag="pyc-test",
            timestamp_suffix=False,
            config_file=StringIO(CONFIG),
        )
        cloud._create_network_security_group(None, nsg_obj)
        expected_security_rules = [
            {
                "name": "port-22",
                "properties": {
                    "priority": 300,
                    "protocol": "TCP",
                    "access": "Allow",
                    "direction": "Inbound",
                    "sourceAddressPrefix": "*",
                    "sourcePortRange": "*",
                    "destinationAddressPrefix": "*",
                    "destinationPortRange": "22",
                },
            },
        ]
        expected_calls = []
        parameters = {
            "location": cloud.location,
            "properties": {
                "securityRules": expected_security_rules,
            },
        }
        if not nsg_obj:
            expected_calls = [
                mock.call(
                    resource_group_name="default-rg",
                    network_security_group_name="pyc-test-sgn",
                    parameters=parameters,
                    api_version="2025-05-01",
                ),
            ]
        else:
            parameters["location"] = "new-nsg-location"
            expected_calls = [
                mock.call(
                    resource_group_name=nsg_obj.resource_group_name,
                    network_security_group_name=nsg_obj.name,
                    parameters=parameters,
                    api_version="2025-05-01",
                ),
            ]

        assert expected_calls == network_group_mock.begin_create_or_update.call_args_list

        network_group_mock.begin_create_or_update.reset_mock()

    @pytest.mark.parametrize(
        "vnet_obj",
        (
            None,
            AzureCreateParams(
                "vnet001",
                "new-vnet-rg",
                {"properties": {"addressSpace": {"addressPrefixes": ["addr_prefix"]}}},
            ),
        ),
    )
    def test_vnet_params_override(self, _m_get_client, vnet_obj):
        virtual_networks = mock.MagicMock()
        type(network_client_mock).virtual_networks = mock.PropertyMock(
            return_value=virtual_networks
        )
        type(resource_mock).name = mock.PropertyMock(return_value="default-rg")
        type(resource_client_mock).resource_groups = mock.PropertyMock(
            return_value=resource_group_mock
        )
        resource_group_mock.create_or_update.return_value = resource_mock
        resource_group_mock.get.side_effect = ResourceNotFoundError()
        cloud = Azure(
            tag="pyc-test",
            timestamp_suffix=False,
            config_file=StringIO(CONFIG),
        )
        cloud._create_virtual_network(None, vnet_obj)

        expected_calls = []

        parameters = {
            "location": cloud.location,
            "properties": {
                "addressSpace": {"addressPrefixes": ["10.0.0.0/16"]},
            },
            "tags": {"name": cloud.tag},
        }

        if not vnet_obj:
            expected_calls = [
                mock.call(
                    "default-rg",
                    "pyc-test-vnet",
                    parameters,
                    api_version="2025-05-01",
                )
            ]
        else:
            expected_calls = [
                mock.call(
                    vnet_obj.resource_group_name,
                    vnet_obj.name,
                    parameters,
                    api_version="2025-05-01",
                )
            ]
            parameters["properties"]["addressSpace"]["addressPrefixes"] = ["addr_prefix"]
            pass
        assert expected_calls == virtual_networks.begin_create_or_update.call_args_list

    @pytest.mark.parametrize(
        "subnet_obj",
        (
            None,
            AzureCreateParams(
                "subnet001",
                "new-subnet-rg",
                {"properties": {"addressPrefix": "addr_prfx"}},
            ),
        ),
    )
    def test_subnet_params_override(self, _m_get_client, subnet_obj):
        subnets = mock.MagicMock()
        type(network_client_mock).subnets = mock.PropertyMock(return_value=subnets)
        type(resource_mock).name = mock.PropertyMock(return_value="default-subnet-rg")
        type(resource_client_mock).resource_groups = mock.PropertyMock(
            return_value=resource_group_mock
        )
        resource_group_mock.create_or_update.return_value = resource_mock
        resource_group_mock.get.side_effect = ResourceNotFoundError()
        cloud = Azure(
            tag="pyc-test",
            timestamp_suffix=False,
            config_file=StringIO(CONFIG),
        )
        cloud._create_subnet("vnet001", subnet_obj)

        expected_calls = []

        parameters = {
            "properties": {
                "addressPrefix": "10.0.0.0/24",
            },
        }

        if not subnet_obj:
            expected_calls = [
                mock.call(
                    "default-subnet-rg",
                    "vnet001",
                    cloud.tag + "-subnet",
                    parameters,
                    api_version="2025-05-01",
                )
            ]
        else:
            parameters["properties"]["addressPrefix"] = "addr_prfx"
            expected_calls = [
                mock.call(
                    subnet_obj.resource_group_name,
                    "vnet001",
                    subnet_obj.name,
                    parameters,
                    api_version="2025-05-01",
                )
            ]
        assert expected_calls == subnets.begin_create_or_update.call_args_list

    @mock.patch.object(Azure, "_create_resource_group")
    def test_network_defaults(self, _group, _m_get_client):
        """Pass configured subnet and public IP properties to the Azure SDK."""
        cloud = Azure(tag="pyc-test", config_file=StringIO(RESOURCE_PARAMETERS_CONFIG))
        cloud._create_subnet("vnet001")
        cloud._create_ip_address()
        subnet = cloud.network_client.subnets.begin_create_or_update.call_args.args[3]
        public_ip = cloud.network_client.public_ip_addresses.begin_create_or_update.call_args.args[
            2
        ]
        assert subnet["properties"]["defaultOutboundAccess"] is False
        assert public_ip["properties"]["ipTags"] == [
            {"ipTagType": "RoutingPreference", "tag": "Internet"}
        ]

    @pytest.mark.parametrize(
        "ip_obj",
        (
            None,
            AzureCreateParams("ip001", "new-ip-rg", {"sku": {"name": "Basic"}}),
        ),
    )
    @mock.patch("datetime.datetime", wraps=datetime.datetime)
    def test_ip_params_override(self, dt, _m_get_client, ip_obj):
        test_dt = datetime.datetime(2024, 2, 1, 16, 58, 45, 948199)
        dt.now.return_value = test_dt
        us = test_dt.strftime("%f")
        public_ip_addresses = mock.MagicMock()
        type(network_client_mock).public_ip_addresses = mock.PropertyMock(
            return_value=public_ip_addresses
        )
        type(resource_mock).name = mock.PropertyMock(return_value="default-ip-rg")
        type(resource_client_mock).resource_groups = mock.PropertyMock(
            return_value=resource_group_mock
        )
        resource_group_mock.create_or_update.return_value = resource_mock
        resource_group_mock.get.side_effect = ResourceNotFoundError()
        cloud = Azure(
            tag="pyc-test",
            timestamp_suffix=False,
            config_file=StringIO(CONFIG),
        )
        cloud._create_ip_address(ip_obj)

        expected_calls = []

        parameters = {
            "location": cloud.location,
            "sku": {"name": "Standard"},
            "properties": {
                "publicIPAllocationMethod": "Static",
                "publicIPAddressVersion": "IPv4",
            },
            "tags": {"name": cloud.tag},
        }

        if not ip_obj:
            expected_calls = [
                mock.call(
                    "default-ip-rg",
                    "{}-{}-ip".format(cloud.tag, us),
                    parameters,
                    api_version="2025-05-01",
                )
            ]
        else:
            parameters["sku"]["name"] = "Basic"
            expected_calls = [
                mock.call(
                    ip_obj.resource_group_name,
                    ip_obj.name,
                    parameters,
                    api_version="2025-05-01",
                )
            ]
        assert expected_calls == public_ip_addresses.begin_create_or_update.call_args_list

    @pytest.mark.parametrize(
        "nic_obj",
        (
            None,
            AzureCreateParams("nic001", "new-nic-rg", {"location": "new-nic-location"}),
        ),
    )
    @mock.patch("datetime.datetime", wraps=datetime.datetime)
    def test_nic_params_override(self, dt, _m_get_client, nic_obj):
        test_dt = datetime.datetime(2024, 2, 1, 16, 58, 45, 948199)
        dt.now.return_value = test_dt
        us = test_dt.strftime("%f")
        network_interfaces = mock.MagicMock()
        type(network_client_mock).network_interfaces = mock.PropertyMock(
            return_value=network_interfaces
        )
        type(resource_mock).name = mock.PropertyMock(return_value="default-nic-rg")
        type(resource_client_mock).resource_groups = mock.PropertyMock(
            return_value=resource_group_mock
        )
        resource_group_mock.create_or_update.return_value = resource_mock
        resource_group_mock.get.side_effect = ResourceNotFoundError()
        cloud = Azure(
            tag="pyc-test",
            timestamp_suffix=False,
            config_file=StringIO(CONFIG),
        )
        cloud._create_network_interface_client("ip_id", "subnet_id", "nsg_id", nic_obj)

        expected_calls = []

        parameters = {
            "location": cloud.location,
            "properties": {
                "ipConfigurations": [
                    {
                        "name": "{}-{}-ip-config".format(cloud.tag, us),
                        "properties": {
                            "subnet": {"id": "subnet_id"},
                            "publicIPAddress": {"id": "ip_id"},
                        },
                    }
                ],
                "networkSecurityGroup": {"id": "nsg_id"},
            },
            "tags": {"name": cloud.tag},
        }
        if not nic_obj:
            expected_calls = [
                mock.call(
                    "default-nic-rg",
                    "{}-nic".format(cloud.tag),
                    parameters,
                    api_version="2025-05-01",
                )
            ]
        else:
            parameters["location"] = "new-nic-location"
            parameters["properties"]["ipConfigurations"] = [
                {
                    "name": "{}-{}-ip-config".format(nic_obj.name, us),
                    "properties": {
                        "subnet": {"id": "subnet_id"},
                        "publicIPAddress": {"id": "ip_id"},
                    },
                }
            ]
            expected_calls = [
                mock.call(
                    nic_obj.resource_group_name,
                    nic_obj.name,
                    parameters,
                    api_version="2025-05-01",
                )
            ]
        assert expected_calls == network_interfaces.begin_create_or_update.call_args_list
