<?php
// Makes the first config.xml from OPNsense's own sample: php starting-config.php SAMPLE SECRETS OUTPUT
// The sample names interfaces that do not exist, so OPNsense would stop and ask at the console.
[, $sample, $secretsFile, $output] = $argv;
$secrets = json_decode(file_get_contents($secretsFile), true, 512, JSON_THROW_ON_ERROR);
$config = simplexml_load_file($sample);
if ($config === false) {
    exit("cannot read $sample\n");
}

// Management only. Incus hands out the pod's fixed address by DHCP. The uplinks are added per pod (spec 0007).
unset($config->interfaces->wan, $config->interfaces->lan, $config->trigger_initial_wizard, $config->dnsmasq);
$management = $config->interfaces->addChild('lan');
foreach (['enable' => '1', 'if' => 'vtnet0', 'descr' => 'MGMT', 'ipaddr' => 'dhcp'] as $name => $value) {
    $management->addChild($name, $value);
}

$root = $config->system->user[0];
$root->password = password_hash($secrets['admin_password'], PASSWORD_BCRYPT, ['cost' => 11]);
$salt = '$6$' . bin2hex(random_bytes(8)) . '$';
$root->addChild('apikeys', $secrets['key'] . '|' . crypt($secrets['secret'], $salt) . '|' . time() . '|labctl');

umask(0077);
if ($config->asXML($output) === false) {
    exit("cannot write $output\n");
}
