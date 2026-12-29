<?php
// Drops the web certificate made during the build, so that every clone makes its own at first boot.
$file = '/conf/config.xml';
$config = simplexml_load_file($file);
if ($config === false) {
    exit("cannot read $file\n");
}
unset($config->cert, $config->system->webgui->{'ssl-certref'});
$config->asXML($file) || exit("cannot write $file\n");
